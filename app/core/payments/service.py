import uuid
import contextvars
import hashlib
import logging
import asyncio
import random
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import AbstractSet, Any, Awaitable, Callable, List, Literal, NoReturn

from sqlalchemy import select, and_, or_, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.exc import (
    TimeoutError as PoolTimeoutError,
)  # the pool gave no connection within `pool_timeout`

from app.core.ledger.book import Book, DebtVersionConflict, PaymentFlow, operation_for
from app.core.money_boundary import MoneyBoundary
from app.core.payments import read as payment_read
from app.core.payments.capacity import (
    pair_capacity,
    pair_rules,
    pending_pair_capacity,
    route_breaks_policy,
)
from app.core.payments.router import PaymentRouter
from app.config import settings
from app.db.models.audit_log import IntegrityAuditLog
from app.db.models.debt import Debt
from app.db.models.transaction import Transaction
from app.db.models.participant import Participant
from app.db.models.equivalent import Equivalent

# The deliberate chain and the SQLSTATE on it (`orig`/`__cause__`, never `__context__`; rule 2026-09-12). The
# private names stay for the readers outside this module (tests, `scripts/seed_recipe.py`).
from app.db.sqlstate import ROLLED_BACK_SQLSTATES
from app.db.sqlstate import deliberate_chain as _iter_exception_chain
from app.db.sqlstate import sqlstate as _payment_db_sqlstate
from app.schemas.payment import (
    PaymentConstraints,
    PaymentCreateRequest,
    PaymentResult,
    PaymentRoute,
)
from app.core.auth.crypto import verify_signature
from app.core.auth.canonical import canonical_json
from app.utils.exceptions import (
    NotFoundException,
    BadRequestException,
    GeoException,
    ConflictException,
    RetryablePaymentConflictException,
    InvalidSignatureException,
    RoutingException,
    TimeoutException,
)
from app.utils.error_codes import ERROR_MESSAGES, ErrorCode
from app.utils.money import to_money_str
from app.utils.validation import (
    AMOUNT_NOT_POSITIVE,
    AMOUNT_PRECISION_EXCEEDED,
    money_step,
    parse_money_amount,
    require_money_step,
    validate_equivalent_code,
    validate_tx_id,
)

logger = logging.getLogger(__name__)


#: What `pay()` retries besides the book's version conflict and the debt-pair `23505`; not `55P03` -
#: that is the refusal recording giving up (`RefusalNotRecorded`), not a rolled-back attempt.
_RETRYABLE_PAYMENT_SQLSTATES = ROLLED_BACK_SQLSTATES

#: `details.reason` of the 409 that refuses a `tx_id` replay whose stored PAYMENT row carries no
#: fingerprint (T1548). It names WHY the request is refused rather than answered: the stored row's
#: request identity cannot be verified, so "the same request" cannot be established. Not retryable -
#: repeating the request cannot make the stored row grow a fingerprint.
UNVERIFIABLE_LEGACY_IDENTITY_REASON = "unverifiable_legacy_identity"

#: 028 `F-028-42` (owner В-6): the closed set of `details.reason` a payment refusal answers with, before admission (an
#: error envelope) and after it (the stored `ABORTED` result). Every listed domain refusal names its own; anything else
#: - an internal error, an unforeseen input - answers `other` beside its own `code`, and the promise is no wider. The
#: client composes the human RU/EN text from `code + reason + details` (E8, `T2884`).
PAYMENT_REFUSAL_REASONS = (
    "no_route",
    "insufficient_capacity",
    "policy",
    MoneyBoundary.PARTICIPANT_SUSPENDED_REASON,
    AMOUNT_PRECISION_EXCEEDED,
    MoneyBoundary.EQUIVALENT_INTEGRITY_HOLD_REASON,
    MoneyBoundary.EQUIVALENT_INACTIVE_REASON,
    "busy",
    "timeout",
    "tx_id_reused",
    UNVERIFIABLE_LEGACY_IDENTITY_REASON,
    "invalid_signature",
    "recipient_not_found",
    AMOUNT_NOT_POSITIVE,
    "self_payment",
    "equivalent_not_found",
    "other",
)
#: The ONLY keys a participant's refusal answer carries - an allow-list, so a producer's diagnostics never reach it by
#: default (§15 review `T2899.4` #1: the invariants' `violations` name other participants' ids and debts, the delta
#: check's `drifts` their sums, the Redis lock key an internal id). The stored row an admin reads keeps everything.
_PUBLIC_REFUSAL_DETAILS = frozenset(
    {
        "reason",
        "max_available",
        "retryable",
        "conflict_kind",
        "rule",
        "path",
        "available",
        "needed",
        "reserved",
        "from",
        "to",
        "equivalent",
        "equivalents",
        "precision",
        "field",
        "participants",
        "wait_timeout_seconds",
        "invariant",
        "max_scale",
        "max_precision",
        "max_integer_digits",
        "validation",
    }
)


def public_refusal_details(details: "dict | None", code: str | None) -> dict:
    """What a payment refusal's `details` may show its participant: the private keys dropped, `reason` from the set.

    Only the keys of `_PUBLIC_REFUSAL_DETAILS`. A timeout (`E007`, by the code's own meaning) without a reason is
    `timeout`; a reason outside the set is `other`.
    """

    public = {
        k: v for k, v in dict(details or {}).items() if k in _PUBLIC_REFUSAL_DETAILS
    }
    reason = public.get("reason") or (
        "timeout" if code == ErrorCode.E007.value else None
    )
    public["reason"] = reason if reason in PAYMENT_REFUSAL_REASONS else "other"
    return public


def public_payment_result(result: PaymentResult) -> PaymentResult:
    """A stored payment result as its participant reads it: an `ABORTED` error's details through the same filter."""

    if result.error is not None:
        result.error.details = public_refusal_details(
            result.error.details, result.error.code
        )
        result.error.message = public_refusal_message(
            result.error.code, result.error.message
        )
    return result


def public_refusal_message(code: str | None, message: str | None) -> str:
    """An internal error (`E010`) is answered with the code's meaning only, whatever text it was raised or STORED
    with (§15 review `T2899.4` #2); the stored row keeps its text for the admin."""

    return (
        ERROR_MESSAGES[ErrorCode.E010]
        if code == ErrorCode.E010.value
        else str(message or "")
    )


def _conflict_cause(exc: BaseException) -> str:
    """What a retried conflict actually was, for the log: the SQLSTATE, or the book's conflict type."""

    for current in _iter_exception_chain(exc):
        if isinstance(current, DebtVersionConflict):
            return type(current).__name__
        if isinstance(current, DBAPIError):
            return _payment_db_sqlstate(current) or type(current).__name__
    return type(exc).__name__


def _classify_payment_db_error(exc: BaseException) -> GeoException:
    """Map database concurrency failures without exposing driver details.

    Retryable: a DBAPI error carrying 40001/40P01, and - 019 stage 3, `FORK-1` - the book's
    `DebtVersionConflict` (a payment flow's debt changed underneath this transaction; the book no
    longer retries it from the same snapshot). Only that subclass: any other `StaleDataError`, and
    every other ORM error, is not a conflict a fresh attempt is known to cure. And - 019 stage 5,
    `T1909`, precondition 1 - a `23505` on `uq_debts_debtor_creditor_equivalent` and on no other
    constraint (`is_debt_pair_collision`).
    """

    for current in _iter_exception_chain(exc):
        if isinstance(current, DebtVersionConflict):
            return RetryablePaymentConflictException()
        if not isinstance(current, DBAPIError):
            continue
        if _payment_db_sqlstate(current) in _RETRYABLE_PAYMENT_SQLSTATES:
            return RetryablePaymentConflictException()
        if is_debt_pair_collision(current):
            return RetryablePaymentConflictException()
    return GeoException()


async def _drain_payment_cleanup(
    operation: Callable[[], Awaitable[Any]],
) -> BaseException | None:
    """Run session-owned cleanup to a terminal result under caller cancellation."""

    task = asyncio.create_task(operation())
    caller_cancellation: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as exc:
            if task.done():
                continue
            if caller_cancellation is None:
                caller_cancellation = exc
            # Repeated caller cancellation must not interrupt the session-owned
            # terminalization sequence and leave it half-done.
        except Exception:
            # The task is terminal; classify its exact result below.
            pass

    operation_error: BaseException | None = None
    try:
        task.result()
    except BaseException as exc:
        operation_error = exc
    return caller_cancellation or operation_error


async def drain_call(
    operation: Callable[[], Awaitable[Any]],
) -> tuple[Any, BaseException | None]:
    """Run `operation` to a terminal result under caller cancellation; return (result, error).

    Public since 2026-10-09 (035 A8): the owner of a staged payment's transaction outside this module (the
    simulator's money phase) settles and records with it.
    """

    box: list[Any] = []

    async def run() -> None:
        box.append(await operation())

    error = await _drain_payment_cleanup(run)
    return (box[0] if box else None), error


#: The name this module's own callers use; the same object. Nothing outside this module imports it since the
#: simulator moved to the public name (034 `T3431`).
_drain_call = drain_call


def _count_payment(event: str, result: str) -> None:
    """One `PAYMENT_EVENTS_TOTAL` increment; a metrics failure never touches the payment (032 `P-8`).

    The counter is read from the module at call time, not bound at import: the staged-payment tests
    replace `app.utils.metrics.PAYMENT_EVENTS_TOTAL` and expect the replacement to receive the call.
    A failure is logged at debug with its cause - it is not a payment outcome, but it is not silent.
    """

    try:
        from app.utils import metrics

        metrics.PAYMENT_EVENTS_TOTAL.labels(event=event, result=result).inc()
    except Exception:
        logger.debug(
            "payment.metric_failed event=%s result=%s", event, result, exc_info=True
        )


def _count_routing_failure(reason: str) -> None:
    """One `ROUTING_FAILURES_TOTAL` increment, with the same contract as `_count_payment`."""

    try:
        from app.utils import metrics

        metrics.ROUTING_FAILURES_TOTAL.labels(reason=reason).inc()
    except Exception:
        logger.debug(
            "payment.metric_failed routing_failure_reason=%s", reason, exc_info=True
        )


def _payment_deadline(deadline: float | None, total_timeout_s: float):
    """The time bound of one `execute()`: the owner's deadline, or the payment's own total budget."""

    if deadline is not None:
        return asyncio.timeout_at(deadline)
    return asyncio.timeout(total_timeout_s)


def _log_routing_timeout(stage: str, equivalent: str) -> None:
    """027 stage 1: a routing timeout by stage - the graph build (bounded by the payment's deadline) or the path
    search (the routing budget) - counted and logged apart."""

    logger.warning(
        "event=payment.routing_timeout stage=%s equivalent=%s", stage, equivalent
    )
    _count_routing_failure(f"timeout_{stage}")


def _refusal_error_payload(
    reason: str | None, code: str | None, details: dict | None
) -> dict:
    """The stored `error` of a refused payment, normalized as the removed `PaymentEngine.abort` did."""

    try:
        normalized = ErrorCode(str(code)) if code is not None else ErrorCode.E010
    except Exception:
        normalized = ErrorCode.E010
    return {
        "code": normalized.value,
        "message": str(reason or ERROR_MESSAGES[normalized]),
        "details": dict(details or {}),
    }


def _borrowed_session(session: AsyncSession):
    """A session "factory" that hands out one existing session and never closes it."""

    @asynccontextmanager
    async def borrow():
        yield session

    return borrow


#: The uniqueness a concurrent insert of the same `tx_id` meets first (`T1902`: by the migrated
#: schema's catalogue and by a real duplicate insert). The identity resolver matches exactly this one
#: constraint; any other `23505` is not an identity collision and is not resolved or retried here.
TX_ID_UNIQUE_CONSTRAINT = "transactions_tx_id_key"

#: SQLSTATE classes a server answers a failed `COMMIT` with AFTER rolling the transaction back: an
#: integrity violation found at commit (deferred constraints and triggers, class 23), a transaction
#: rollback (class 40, incl. 40001/40P01), a raised exception of a deferred trigger (class P0). Every
#: other failure of a `COMMIT` - no SQLSTATE at all (a lost connection, a timeout, a cancellation), a
#: connection exception (08), an operator intervention (57) - leaves the outcome UNKNOWN: the commit
#: may have landed, and nothing may be terminalized before the identity is read.
_COMMIT_REFUSED_SQLSTATE_CLASSES = frozenset({"23", "40", "P0"})

#: The one code of a refusing class that is NOT a refusal: `40003 statement_completion_unknown` says the
#: outcome is unknown, so a COMMIT failing with it may have landed (031, BACKLOG item 16). No source of it
#: after a COMMIT is known in the current stack; the exclusion is about classifying it correctly.
_COMMIT_OUTCOME_UNKNOWN_SQLSTATES = frozenset({"40003"})


def commit_refused_by_server(sqlstate: str | None) -> bool:
    """The server ANSWERED the failed COMMIT with a refusal after rolling the transaction back, so nothing of it
    is stored. Shared by the payment owner and the simulator money phase (`money_replay._commit_refused`).
    """
    return (
        sqlstate is not None
        and sqlstate[:2] in _COMMIT_REFUSED_SQLSTATE_CLASSES
        and sqlstate not in _COMMIT_OUTCOME_UNKNOWN_SQLSTATES
    )


#: The least lock wait a refusal recording is granted (019 stage-3 review, P2 #5). The recording is ONE
#: insert that can only wait on a row lock - an uncommitted row of the same `tx_id` in another
#: transaction - and it runs AFTER the attempt, often after its deadline has already expired (a timeout
#: refusal). Its wait is bounded by `SET LOCAL lock_timeout`: the rest of the payment's deadline, but
#: never less than this grace, so an uncontended recording always completes and a contended one gives up
#: instead of outliving the request.
_REFUSAL_RECORD_LOCK_GRACE_MS = 500


class RefusalNotRecorded(Exception):
    """The refusal recording could not establish the outcome: its bounded lock wait gave up (`55P03`) behind an
    uncommitted row of the same `tx_id`, or its transient retries ran out. The refusal is NOT durable and the outcome
    is NOT established - the other transaction may still commit success. So the caller does NOT answer its original
    error (030 `F-030-11`): `_record_refusal` answers "not established, send the same request again" - the retryable
    `409/E008` (`busy`), whose resubmission of the same `tx_id` reads whatever the other transaction left, or
    executes. Never a 500."""


def _constraint_name(exc: BaseException) -> str | None:
    """The constraint a DBAPI error names, across asyncpg (`constraint_name`) and psycopg (`diag`)."""

    for current in _iter_exception_chain(exc):
        direct = getattr(current, "constraint_name", None)
        if direct:
            return str(direct)
        diagnostic = getattr(getattr(current, "diag", None), "constraint_name", None)
        if diagnostic:
            return str(diagnostic)
    return None


def _is_tx_id_collision(exc: BaseException) -> bool:
    """A `23505` on `transactions_tx_id_key` and nothing else (spec, "Идентичность `tx_id`")."""

    return (
        isinstance(exc, IntegrityError)
        and _payment_db_sqlstate(exc) == "23505"
        and _constraint_name(exc) == TX_ID_UNIQUE_CONSTRAINT
    )


#: The one debt uniqueness a concurrent money writer can meet (019 stage 5, `T1909`, precondition 1).
DEBT_PAIR_UNIQUE_CONSTRAINT = "uq_debts_debtor_creditor_equivalent"


def is_debt_pair_collision(exc: BaseException) -> bool:
    """A `23505` on `uq_debts_debtor_creditor_equivalent` - two writers inserted the same new debt row.

    Without pair locks two transactions can both find no row for a pair and both insert it; the loser's
    insert meets the winner's committed row. When no read-write cycle is attributable, PostgreSQL reports
    that as `23505`, not `40001` (`T1908`, `sqlstate=23505 constraint=uq_debts_debtor_creditor_equivalent`).
    It is transient in the same sense as 40001: nothing of the loser landed, and a fresh snapshot reads
    the winner's row and updates it. So it is a retryable conflict for the three owners of whole-
    transaction retries - `pay()`, the money-phase replay, the inject.

    NARROW ON PURPOSE: read from the structured constraint name of the FIRST integrity error on the
    deliberate chain (`orig`/`__cause__`, never `__context__`), and only this constraint. A `23505` on any
    other constraint - `transactions_tx_id_key` belongs to the identity resolver, the envelope identities
    to the book - or without a constraint name stays what it was (spec, Verification plan §4).
    """

    for current in _iter_exception_chain(exc):
        if isinstance(current, IntegrityError):
            return (
                _payment_db_sqlstate(current) == "23505"
                and _constraint_name(current) == DEBT_PAIR_UNIQUE_CONSTRAINT
            )
    return False


def routes_do_not_carry(
    routes, *, payer: str, payee: str, amount: Decimal
) -> str | None:
    """Why `routes` do not carry the request `payer -> payee, amount`, or None (030 `F-030-2`).

    Every route starts at the payer and ends at the payee, and the net flow of all routes together is `-amount` at
    the payer, `+amount` at the payee and zero at everyone else - which is "the parts sum to the request" and
    "transit is neutral" in one rule, and holds for a part handed over twice as for a part missing.
    """

    for path, _route_amount in routes:
        if str(path[0]) != payer or str(path[-1]) != payee:
            return (
                f"a route runs {path[0]} -> {path[-1]}, the request {payer} -> {payee}"
            )
    net: dict[str, Decimal] = {}
    for path, route_amount in routes:
        for sender, receiver in zip(path, path[1:]):
            net[str(sender)] = net.get(str(sender), Decimal("0")) - Decimal(
                route_amount
            )
            net[str(receiver)] = net.get(str(receiver), Decimal("0")) + Decimal(
                route_amount
            )
    expected = {payer: -amount, payee: amount}
    off = {
        pid: value
        for pid, value in net.items()
        if value != expected.get(pid, Decimal("0"))
    }
    if off:
        return f"the routes move {-net.get(payer, Decimal('0'))} of the requested {amount}; net off at {sorted(off)}"
    return None


@dataclass
class _PaymentAttempt:
    """What one `execute()` established, for the owner of its transaction to act on (019 stage 3).

    `admitted` - the request passed its applicability checks (routing, the stop/hold pre-check) and
    the payment operation began (spec, "Допуск", `FORK-5`); from here on a definitive failure is
    recorded `ABORTED`. `refusal` - (reason, code, details, log event prefix) of a failure inside the
    operation, when the operation named it; the prefix keeps the log event names of the code this
    replaces. `identity_collision` - the insert met a concurrent row of the same `tx_id` on
    `transactions_tx_id_key`. `operation_left_unrolled` - the operation's savepoint could not be rolled
    back and the transaction is unusable.
    """

    tx_id: str | None = None
    fingerprint: str | None = None
    sender_id: uuid.UUID | None = None
    allowed_participant_pids: "AbstractSet[str] | None" = None
    row: dict[str, Any] | None = None
    admitted: bool = False
    identity_collision: bool = False
    refusal: tuple[str, str, dict[str, Any], str] | None = None
    operation_left_unrolled: bool = False
    #: 027 stage 1: refused for capacity on a graph that may be stale - the core's final check (bind) refused,
    #: or the search over a CACHED graph found nothing. `pay()` re-routes such a request once on a fresh graph.
    reroutable: bool = False


@dataclass(frozen=True)
class _Admission:
    """`pay()`'s in-process memory that THIS request was admitted by an earlier attempt (`FORK-5`).

    Keyed by the request identity - `tx_id`, initiator and fingerprint; the type is always `PAYMENT`
    on this path - and held only by the owner of the retries for the life of one `pay()` call. It is
    never durable and never handed to another request: the simulator has none, because its replay
    re-plans the load and a re-planned action is a different request (spec, "Допуск").
    """

    tx_id: str
    sender_id: uuid.UUID
    fingerprint: str
    row: dict[str, Any]

    @classmethod
    def of(cls, attempt: "_PaymentAttempt") -> "_Admission | None":
        if not attempt.admitted or attempt.row is None or attempt.tx_id is None:
            return None
        return cls(str(attempt.tx_id), attempt.sender_id, str(attempt.fingerprint), dict(attempt.row))  # type: ignore[arg-type]

    def covers(self, attempt: "_PaymentAttempt") -> bool:
        return (
            attempt.tx_id == self.tx_id
            and attempt.sender_id == self.sender_id
            and attempt.fingerprint == self.fingerprint
        )


@dataclass(frozen=True)
class DefinitiveRefusal:
    """A definitive refusal of an ADMITTED payment, as it is recorded `ABORTED` (Q1, `FORK-4`).

    `row` - the `Transaction` values (identity, payload) the `ABORTED` row is written with; `error` - the
    stored `error`; `public_error` - what the caller is answered; `event_prefix` - the log event names of
    a recording that fails (`event=payment.<prefix>_failed`), those of the code this replaces.
    """

    tx_id: str
    sender_id: uuid.UUID
    fingerprint: str
    allowed_participant_pids: "AbstractSet[str] | None"
    row: dict[str, Any]
    error: dict[str, Any]
    public_error: GeoException
    event_prefix: str


#: Where a staged payment hands an ADMITTED refusal it cannot record itself to the owner of the caller's
#: transaction (019 stage-3 review, P2 #3). Set by the simulator's money-phase owner around one attempt
#: (`collect_admitted_refusals`); the executor's tasks copy it with their context. A cancellation is the
#: case: it must propagate, and anything written into the phase's transaction before it propagates is
#: rolled back with the phase - so the refusal is handed over instead, and the owner records it after the
#: phase rollback is established. Without an owner (None) the refusal is written into the caller's
#: transaction as before.
_ADMITTED_REFUSALS: "contextvars.ContextVar[list[DefinitiveRefusal] | None]" = (
    contextvars.ContextVar("payment_admitted_refusals", default=None)
)


@contextmanager
def collect_admitted_refusals():
    """For the owner of a caller transaction: collect the admitted refusals its staged payments could not
    record (see `_ADMITTED_REFUSALS`)."""

    sink: list[DefinitiveRefusal] = []
    token = _ADMITTED_REFUSALS.set(sink)
    try:
        yield sink
    finally:
        _ADMITTED_REFUSALS.reset(token)


class PaymentTransactionUnusable(Exception):
    """A staged payment failed and left the CALLER'S transaction unusable (spec, "Ветка непригодной
    транзакции", `T1912`).

    Raised by `execute()` in staged mode instead of recording anything: a structured refusal needs a
    usable transaction, and this one is not - the payment operation's savepoint could not be rolled back
    (a statement cancelled in flight by a timeout leaves the connection invalidated), or the refusal
    could not be written into it. The owner of the transaction - the simulator's money phase - rolls
    back and closes the WHOLE phase, positively establishes that rollback, and only then records
    `refusal` (when there is one) in a short transaction of its own (`record_definitive_refusal`).

    `publish_refusal` is attached by the staged executor: the one observation of this refusal
    (`tx.failed`), which the owner publishes once, after the refusal's outcome is established.

    Deliberately NOT a `GeoException` and not a retryable conflict: nothing may count it as a refused
    payment of a usable transaction, and a replay of the phase must not be its answer.
    """

    def __init__(self, refusal: DefinitiveRefusal | None, cause: BaseException) -> None:
        super().__init__(
            f"the payment's transaction is unusable after {type(cause).__name__}"
            + (f" (tx_id={refusal.tx_id})" if refusal is not None else "")
        )
        self.refusal = refusal
        self.cause = cause
        self.publish_refusal: Callable[..., Any] | None = None


def public_error_of_stored(result: PaymentResult) -> GeoException | None:
    """The public error a STORED `ABORTED` result was refused with, as the exception class that carried
    it when it was raised (019 stage-3 review, P2 #6): the staged executor classifies a replayed refusal
    by it - a stored `E007` is a timeout, `E010` an internal error, a routing code a routing refusal -
    exactly as it classified the refusal the first time. None for anything but an `ABORTED` result.

    Public since 2026-10-09 (035 A8): the simulator's money-phase owner publishes a winner's stored refusal
    with it."""

    if result.status != "ABORTED" or result.error is None:
        return None
    code = str(result.error.code or ErrorCode.E010.value)
    message = str(result.error.message or "") or None
    details = dict(result.error.details or {})
    if code == ErrorCode.E007.value:
        return TimeoutException(message, details=details)
    if code in (ErrorCode.E001.value, ErrorCode.E002.value):
        return RoutingException(
            message, insufficient_capacity=code == ErrorCode.E002.value, details=details
        )
    if code == ErrorCode.E008.value:
        return ConflictException(message, details=details)
    if code == ErrorCode.E009.value:
        return BadRequestException(message, details=details)
    if code == ErrorCode.E005.value:
        return InvalidSignatureException(message, details=details)
    if code == ErrorCode.E010.value:
        return GeoException(
            message, code=ErrorCode.E010, details=details, status_code=500
        )
    return GeoException(message, code=code, details=details, status_code=400)


#: The name this module's own callers use; the same object. Under `app/` and `scripts/` nothing else imports it
#: since the simulator moved to the public name (034 `T3431`); one test still does.
_public_error_of_stored = public_error_of_stored


def _definitive_refusal(
    attempt: "_PaymentAttempt",
    exc: BaseException,
    admission: "_Admission | None" = None,
) -> DefinitiveRefusal | None:
    """The refusal to record for a failed attempt, or None - classified by CAUSE, not by code.

    None when the request was not admitted (by this attempt, or by an earlier attempt of the same
    identity, `admission`): a refusal before admission leaves no row, and a later submission may still
    execute. None for a transaction-level conflict - `40001`, `40P01`, the book's
    `DebtVersionConflict` - including one that exhausted the retry
    budget (it answers `409/E008` with `retryable: true`), and for an identity collision (the identity
    resolver answers it). Otherwise - a capacity, stop or hold refusal, a non-retryable internal
    failure, a terminal timeout or a cancellation - a definitive refusal with the existing public
    classification of the error. Whether the attempt's rollback is CONFIRMED is the caller's to
    establish before recording it.
    """

    admitted = attempt.admitted or (admission is not None and admission.covers(attempt))
    if not admitted or attempt.identity_collision:
        return None
    row = (
        attempt.row
        if attempt.row is not None
        else (admission.row if admission is not None else None)
    )
    if row is None or attempt.tx_id is None:
        return None

    if isinstance(exc, asyncio.CancelledError):
        public: GeoException = TimeoutException("Payment cancelled")
        reason, code, details, prefix = (
            "Payment cancelled",
            ErrorCode.E007.value,
            {},
            "cancellation_cleanup",
        )
    elif isinstance(exc, asyncio.TimeoutError):
        public = TimeoutException("Payment timed out")
        reason, code, details, prefix = (
            "Payment timeout",
            ErrorCode.E007.value,
            {},
            "timeout_abort",
        )
    else:
        public = (
            exc if isinstance(exc, GeoException) else _classify_payment_db_error(exc)
        )
        if isinstance(public, RetryablePaymentConflictException):
            return None
        if attempt.refusal is not None:
            reason, code, details, prefix = attempt.refusal
        else:
            reason, code, details, prefix = (
                str(public.message),
                str(public.code),
                dict(public.details or {}),
                "abort",
            )
    return DefinitiveRefusal(
        tx_id=str(attempt.tx_id),
        sender_id=attempt.sender_id,  # type: ignore[arg-type]
        fingerprint=str(attempt.fingerprint),
        allowed_participant_pids=attempt.allowed_participant_pids,
        row=dict(row),
        error=_refusal_error_payload(reason, code, details),
        public_error=public,
        event_prefix=prefix,
    )


@dataclass(frozen=True)
class _RetryAttempt:
    """`pay()`: discard this attempt and start another after `delay_seconds`, remembering `admission`."""

    delay_seconds: float
    admission: "_Admission | None" = None
    reroute: bool = (
        False  # 027 stage 1: the request's one re-route - a fresh graph, not a conflict retry
    )


@dataclass
class PaymentPostCommitEffects:
    """Best-effort effects that are only valid after the DB transaction commits."""

    equivalent: str
    invalidate_routing_cache: bool = True
    include_engine_success_metrics: bool = False
    _applied: bool = field(default=False, init=False, repr=False)
    _cache_invalidated: bool = field(default=False, init=False, repr=False)

    def invalidate_routing_cache_once(self) -> bool:
        """Discard possibly stale routes without publishing commit-only effects."""

        if self._cache_invalidated:
            return False
        self._cache_invalidated = True

        if self.invalidate_routing_cache:
            try:
                PaymentRouter.invalidate_cache(self.equivalent)
            except Exception:
                logger.warning(
                    "event=payment.post_commit.cache_invalidation_failed equivalent=%s",
                    self.equivalent,
                    exc_info=True,
                )
        return True

    def apply_once(self) -> bool:
        if self._applied:
            return False
        # Mark first: these effects are process-local and cannot be made exactly-once
        # across a crash without a transactional outbox.
        self._applied = True
        self.invalidate_routing_cache_once()

        _count_payment("create", "success")
        if self.include_engine_success_metrics:
            # The commit's success, once per confirmed commit (019 stage 3, `FORK-9`). The
            # `prepare` success that stood here is removed with the prepare phase (stage 4): a
            # payment no longer has a durable prepare to succeed.
            _count_payment("commit", "success")
        # No `payment.received` publication: `/ws` and its bus are removed (028 F-028-46, owner В-9); a payment
        # notification is a future feature with its delivery mechanism open (`docs/ru/02-protocol-spec.md` §7.4.1).
        return True


@dataclass(frozen=True)
class StagedPaymentResult:
    """What a staged payment returns into the caller's transaction.

    `refusal` - set when `result` is `ABORTED`: the public error the refusal carries, so a caller
    classifies it exactly as it classified the exception the staged path raised before (the executor:
    rejected, timeout or internal) - for a refusal recorded in this transaction (019 stage 3, `T1905`)
    and for a stored one answered by idempotency alike (stage-3 review, P2 #6: a replayed `E007` is a
    timeout, not a generic rejection).

    `written_here` - the row of `result` was written by THIS call into the caller's transaction (a fresh
    payment or a refusal recorded here), as opposed to a stored row of an earlier transaction answered
    by idempotency or by the identity resolver. Only such a row is evidence that the caller's commit
    landed (stage-3 review, P2 #2).
    """

    result: PaymentResult
    post_commit_effects: PaymentPostCommitEffects | None
    refusal: GeoException | None = None
    written_here: bool = False


#: Scale 8, the scale every money column in this repository carries.
_MONEY_QUANTUM = Decimal("1E-8")


def _scale8_money(amount: Decimal) -> str:
    """A payment flow amount as the exact scale-8 string the operation intent records.

    `"8.00"` and `"8.00000000"` are the same money, and an intent recording whichever spelling a route
    happened to carry would give two identical payments two different digests. The amounts reaching
    here passed the storage door (`parse_money_amount`) and carry scale 8 or less, so `quantize` widens
    and never rounds; were one ever to carry more, the journal's own quantization predicate refuses the
    debt write that follows, so the operation fails loudly instead of recording a rounded intent.
    """

    return f"{Decimal(amount).quantize(_MONEY_QUANTUM):f}"


@dataclass(frozen=True)
class DeclaredFlow:
    """One validated segment of a declared route: `from_id` pays `to_id` `amount` in `equivalent_id`."""

    from_id: uuid.UUID
    to_id: uuid.UUID
    amount: Decimal
    equivalent_id: uuid.UUID

    def as_intent(self) -> dict[str, str]:
        return {
            "from": str(self.from_id),
            "to": str(self.to_id),
            "amount": _scale8_money(self.amount),
            "equivalent": str(self.equivalent_id),
        }


@dataclass(frozen=True)
class PaymentDeclaration:
    """THE INTENT of one payment (019 stage 4, `FORK-8`): its validated routes, segment by segment, in order.

    Immutable, and built ONLY from the routes the binding phase validated (`_bind_payment`) - never from
    applied effects, journal entries or resulting debts. It replaces `prepare_locks.effects` as the
    authoritative statement of what the payment is about to do; nothing stores it but the operation
    envelope (no table of its own). The flows are applied exactly in this order.
    """

    tx_id: str
    routes: tuple[tuple[DeclaredFlow, ...], ...]

    def flows(self) -> tuple[DeclaredFlow, ...]:
        return tuple(flow for route in self.routes for flow in route)

    def equivalent_ids(self) -> set[uuid.UUID]:
        return {flow.equivalent_id for flow in self.flows()}

    def intent(self, prestate: list[dict[str, str]]) -> dict[str, Any]:
        """The envelope's intent, encoding version 2, in its existing shape: `tx_id`, `locks: [{flows}]`
        - one container per declared route, its segments in path order - and `prestate`. The verifier
        requires the container and reads no identity inside it (`reconciliation.py`, `_payment_flows`),
        so no synthetic reservation id is recorded."""

        return {
            "tx_id": self.tx_id,
            "locks": [
                {"flows": [flow.as_intent() for flow in route]} for route in self.routes
            ],
            "prestate": prestate,
        }


async def _read_payment_prestate(
    session: AsyncSession,
    declared_flows: "tuple[DeclaredFlow, ...] | list[DeclaredFlow]",
) -> list[dict[str, str]]:
    """The amounts on BOTH directions of every declared flow pair, before any flow runs, in ONE read.

    WHAT IT IS FOR. A payment flow first reduces the receiver's debt to the sender and nets a mutual
    pair (`app/core/ledger/book.py`, `_apply_payment_flow`), so what a flow does to `debts` depends on
    both directions of its pair - and neither is in the flows. Recorded in the payment envelope (intent
    encoding version 2), they let the scheduled verifier recompute the netted deltas from the envelope
    alone (`app/core/ledger/reconciliation.py`, criterion (b)).

    WHERE IT RUNS (019 stage 4, `FORK-8`; moved here from the engine): once per attempt, after every
    lock of the payment and the operator-stop `FOR SHARE`, immediately before the envelope that records
    it, in the transaction that applies the flows. A retry is a fresh attempt on a fresh snapshot and
    reads again.

    COST: one SELECT per payment, whatever the number of flows, pairs and equivalents.

    Every direction is written, zero included: an absent entry and a zero amount must not be two
    spellings of one fact a reader has to agree on.
    """

    edges = sorted(
        {
            (flow.equivalent_id, debtor_id, creditor_id)
            for flow in declared_flows
            for debtor_id, creditor_id in (
                (flow.from_id, flow.to_id),
                (flow.to_id, flow.from_id),
            )
        },
        key=lambda edge: (str(edge[0]), str(edge[1]), str(edge[2])),
    )
    if not edges:
        return []
    rows = (
        await session.execute(
            select(
                Debt.equivalent_id, Debt.debtor_id, Debt.creditor_id, Debt.amount
            ).where(
                or_(
                    *(
                        and_(
                            Debt.equivalent_id == equivalent_id,
                            Debt.debtor_id == debtor_id,
                            Debt.creditor_id == creditor_id,
                        )
                        for equivalent_id, debtor_id, creditor_id in edges
                    )
                )
            )
        )
    ).all()
    held = {
        (equivalent_id, debtor_id, creditor_id): Decimal(str(amount))
        for equivalent_id, debtor_id, creditor_id, amount in rows
    }
    return [
        {
            "equivalent": str(equivalent_id),
            "debtor": str(debtor_id),
            "creditor": str(creditor_id),
            "amount": _scale8_money(
                held.get((equivalent_id, debtor_id, creditor_id), Decimal("0"))
            ),
        }
        for equivalent_id, debtor_id, creditor_id in edges
    ]


def _refuse_attempt(
    attempt: "_PaymentAttempt", error: Exception, prefix: str
) -> "NoReturn":
    """Name the refusal a failure inside the payment operation would be terminalized with, and raise.

    A client-level `GeoException` (4xx) is raised as it is - the simulator classifies it as a
    rejection rather than an internal error; anything else is raised as its public classification. A
    retryable conflict names no refusal: it belongs to the owner of the transaction's retries.
    """

    is_client_error = (
        isinstance(error, GeoException)
        and 400 <= int(getattr(error, "status_code", 500) or 500) < 500
    )
    public_error = error if is_client_error else _classify_payment_db_error(error)
    if not isinstance(public_error, RetryablePaymentConflictException):
        attempt.refusal = (
            str(public_error.message),
            str(getattr(public_error, "code", ErrorCode.E010.value)),
            getattr(public_error, "details", None) or {},
            prefix,
        )
    if is_client_error:
        raise error
    raise public_error from error


class PaymentService:
    """Payments on one `AsyncSession`.

    WHO OWNS THE TRANSACTION (032 `P-2`) differs by method, not by class:

    * `execute`, `create_payment_internal_staged`, `lock_staged_lines` work INSIDE the caller's
      transaction and commit nothing. A failure inside the payment operation rolls back that
      operation's own savepoint, not the caller's transaction. The one exception is
      `execute(release_before_routing=True)` on a session bound to an engine: it ends the session's
      read-only transaction before routing, and only `pay()` asks for that (see `execute`).
    * `pay`, `create_payment`, `create_payment_internal` own the whole transaction and commit it
      once (`_pay_attempt`, "THE ONE COMMIT"). A failed attempt ends by commit when it can - the
      attempt wrote nothing of the payment, and this keeps what a caller had staged on a session it
      lent - or by rollback when it cannot (`_end_failed_attempt`); a refusal is recorded in a short
      transaction of its own. `create_payment` and `create_payment_internal` run `pay()` on THIS
      service's session, so they also commit whatever the caller had pending on it.
    * `get_payment_for_participant`, `list_payments` only read; they end no transaction.
    """

    def __init__(self, session: AsyncSession):
        self.session = session
        # ONE money boundary for the service's lifetime (the line locks, the stop/hold guard, the delta check).
        # Since 019 stage 4 the payment itself executes here, through `Book` - no engine.
        self._boundary: MoneyBoundary = MoneyBoundary(session)
        self._locked_lines: list | None = (
            None  # the rows `_bind_payment` locked; `_segment` decides from them only
        )
        self.router = PaymentRouter(session)

    @staticmethod
    def _resolve_existing_payment(
        existing_tx: Transaction,
        *,
        sender_id: uuid.UUID,
        request_fingerprint: str,
        allowed_participant_pids: "AbstractSet[str] | None" = None,
    ) -> PaymentResult:
        """Apply one idempotency policy to both lookup and insert-race rows."""
        if existing_tx.type != "PAYMENT":
            raise ConflictException(
                "tx_id already used", details={"reason": "tx_id_reused"}
            )
        if existing_tx.initiator_id != sender_id:
            raise ConflictException(
                "tx_id already used", details={"reason": "tx_id_reused"}
            )

        existing_payload = existing_tx.payload or {}
        existing_idempotency = existing_payload.get("idempotency")
        existing_fp = (
            existing_idempotency.get("fingerprint")
            if isinstance(existing_idempotency, dict)
            else None
        )

        # T1548, 2026-09-14 (step F2 of the 015 closure).  A STORED ROW WITH NO FINGERPRINT
        # CANNOT BE SHOWN TO BE A REPLAY OF THIS REQUEST, so it is refused instead of
        # answered.  Until here the comparison below ran only `if existing_fp is not None`:
        # a row written before fingerprints existed, or by any path that records none, fell
        # through to `idempotent_hit` and the caller was handed a stored result for a request
        # nobody had established was the same one - equality of the canonical payload was
        # GUESSED.  The refusal writes no money, reads no route and compares no payload; the
        # stored result stays readable through `GET /payments/{tx_id}`, which is why refusing
        # here loses nothing the caller could not still see.
        #
        # A fingerprint is "present" only when it is a non-empty string, because that is the
        # only shape the comparison below can decide anything with.  Any other shape - a
        # null, an `idempotency` that is not an object, an empty string - is an identity this
        # code cannot verify, and the one before this one crashed on some of them.
        #
        # FIRST OF THE CHECKS THAT FOLLOW, ahead of the perimeter: that one answers "whose route
        # is this", which presupposes that the row is this request at all. (An "is it still
        # running" branch stood here too until 2026-09-28, 024 `T2411`; migration 030 leaves a
        # stored PAYMENT row only `COMMITTED` or `ABORTED`, so it had no reachable row.)
        if not isinstance(existing_fp, str) or not existing_fp:
            logger.error(
                "event=payment.replay_without_stored_fingerprint tx_id=%s state=%s",
                str(existing_tx.tx_id),
                str(existing_tx.state),
            )
            _count_payment("create", "conflict")
            raise ConflictException(
                "tx_id already used by a stored payment whose request identity "
                "cannot be verified",
                details={
                    "reason": UNVERIFIABLE_LEGACY_IDENTITY_REASON,
                    "retryable": False,
                },
            )

        if existing_fp != request_fingerprint:
            raise ConflictException(
                "tx_id already used for a different request",
                details={"reason": "tx_id_reused"},
            )

        # 2026-08-22 / p010.  This shortcut returns a stored result BEFORE the narrowing and
        # the postcondition, so a scoped caller replaying an idempotency key would otherwise
        # be handed whatever route was recorded - and that transaction may have been written
        # by an unscoped caller, or by this code before the perimeter existed, with a route
        # through another run.
        #
        # Placed AFTER the fingerprint comparison on purpose, and the first version had it
        # before: reusing a tx_id for a DIFFERENT request is a declared 409 conflict owned by
        # another program, and checking the route first turned that into a routing 400
        # whenever the stored route also left the perimeter.  Establish that the row is a
        # replay of THIS request, then ask whose route it is.
        if allowed_participant_pids is not None:
            routes = existing_payload.get("routes") or []
            paths = [route.get("path") or [] for route in routes]
            if not paths or not all(paths):
                # A payload whose route cannot be read is not a payload that passes - the
                # same rule the clearing replay guard applies, and the first version of this
                # one silently did the opposite for rows with no recorded routes.
                logger.error(
                    "event=payment.idempotent_replay_unverifiable tx_id=%s",
                    str(existing_tx.tx_id),
                )
                raise RoutingException(
                    insufficient_capacity=False, details={"reason": "no_route"}
                )
            escaped = {
                str(pid)
                for path in paths
                for pid in path
                if str(pid) not in allowed_participant_pids
            }
            if escaped:
                logger.error(
                    "event=payment.idempotent_replay_escaped_perimeter tx_id=%s pids=%s",
                    str(existing_tx.tx_id),
                    sorted(escaped),
                )
                raise RoutingException(
                    insufficient_capacity=False, details={"reason": "no_route"}
                )

        _count_payment("create", "idempotent_hit")
        return PaymentService._tx_to_payment_result(existing_tx)

    async def create_payment(
        self,
        sender_id: uuid.UUID,
        request: PaymentCreateRequest,
    ) -> PaymentResult:
        """A signed payment on THIS service's session: `pay()` with every attempt on that session.

        For callers that already hold a session (the seed recipe, tests, in-process tools). Each
        attempt is its own database transaction on it - `pay()` rolls back between attempts, so a
        retry reads a fresh snapshot - and the payment ends committed on it. The HTTP endpoint does
        not come here: it calls `pay()` with a session factory, a new session per attempt.
        """

        return await self.pay(
            _borrowed_session(self.session),
            sender_id,
            request,
            require_signature=True,
            _service_for=lambda _session: self,
        )

    @staticmethod
    def _confine_router_to_perimeter(router, allowed: "AbstractSet[str]") -> None:
        """Narrow the router INSTANCE to one run's participants.

        2026-08-22 / p010 (`F-010-3`).  The endpoints of a payment were already scoped, but
        the graph the route is chosen from covers the whole equivalent, so the hops in
        between belonged to nobody in particular - a payment inside run A would consume the
        trust of a participant of run B and create debt rows in their name.

        Instance state only.  A cache hit copies the graph and the policy maps into the
        instance (`app/core/payments/router.py:167-173`), and a cache miss stores its own
        copies (`:342-351`), so narrowing here cannot reach the shared cache.  The cache key
        stays `equivalent_code`: the invalidation done per equivalent by trustlines, clearing and
        integrity is keyed on it. (Until 034 `T3431` two callers outside the router also reached into
        `_graph_cache` directly; under `app/` and `scripts/` none does now - only tests.)

        `graph` is what actually decides the route; the policy maps default to permissive
        (`router.py:369-373`), so narrowing them changes no outcome today and is here to keep
        the structures consistent for whoever reads them next.  The blocked-participant sets
        are values of a DENY list and are copied unchanged - intersecting them with an allow
        list is backwards, and would weaken the restriction the day someone applies it to an
        endpoint rather than a hop.

        035 A6 (`T3511`): the narrowing itself is `PaymentRouter.confine_to_participants`, public for the
        simulator's read of a run; this name stays for its callers.
        """

        router.confine_to_participants(allowed)

    async def create_payment_internal(
        self,
        sender_id: uuid.UUID,
        *,
        to_pid: str,
        equivalent: str,
        amount: str,
        description: str | None = None,
        constraints: PaymentConstraints | None = None,
        idempotency_key: str | None = None,
        allowed_participant_pids: "AbstractSet[str] | None" = None,
    ) -> PaymentResult:
        """Unsigned in-process payment, committed on this service's session.

        It bypasses signature verification, so only trusted in-process code may call it. Its one
        production caller is the simulator's Interact action (`api/v1/simulator.py`,
        `action_payment_real`), behind the simulator actor and the run perimeter - never a public
        payment endpoint. Staged work that the caller commits itself goes through
        `create_payment_internal_staged()`.
        """

        # Internal-only path: tx_id is generated in-process (or derived from idempotency_key)
        # because no external caller is responsible for retries here.
        tx_id = (idempotency_key or "").strip() or str(uuid.uuid4())
        req = PaymentCreateRequest(
            tx_id=tx_id,
            to=to_pid,
            equivalent=equivalent,
            amount=amount,
            description=description,
            constraints=constraints,
            signature="__internal__",
        )
        # 019 stage 3: the same one-transaction `pay()` as the API, on this service's session (see
        # `create_payment`).
        return await self.pay(
            _borrowed_session(self.session),
            sender_id,
            req,
            require_signature=False,
            allowed_participant_pids=allowed_participant_pids,
            _service_for=lambda _session: self,
        )

    async def create_payment_internal_staged(
        self,
        sender_id: uuid.UUID,
        *,
        to_pid: str,
        equivalent: str,
        amount: str,
        description: str | None = None,
        constraints: PaymentConstraints | None = None,
        idempotency_key: str | None = None,
        allowed_participant_pids: "AbstractSet[str] | None" = None,
    ) -> StagedPaymentResult:
        """Flush an internal payment into the caller transaction without publishing it.

        2026-08-22 / p010 (`F-010-4`): the run perimeter reaches this path too.  Closing it
        only on `create_payment_internal` left the simulator tick able to route a run's
        payment through another run's participant - the same P1, on the path that runs by
        itself and is therefore both more repeatable and less visible.
        """

        tx_id = (idempotency_key or "").strip() or str(uuid.uuid4())
        req = PaymentCreateRequest(
            tx_id=tx_id,
            to=to_pid,
            equivalent=equivalent,
            amount=amount,
            description=description,
            constraints=constraints,
            signature="__internal__",
        )
        return await self.execute(
            sender_id,
            req,
            require_signature=False,
            allowed_participant_pids=allowed_participant_pids,
        )

    async def lock_staged_lines(
        self,
        equivalent_codes: list[str] | tuple[str, ...] | set[str],
        participant_ids: "AbstractSet[uuid.UUID]",
    ) -> None:
        """A caller-owned staged batch's COMPLETE line set, before its first payment (027 stage 2): every non-closed
        line among `participant_ids` (the run perimeter its routes are confined to) in these equivalents, `FOR UPDATE`
        in one global order (`MoneyBoundary.lock_lines_among`). Unknown codes are left to per-action validation.
        """
        codes = sorted(
            {
                str(code).strip().upper()
                for code in equivalent_codes
                if str(code).strip()
            }
        )
        if not codes or not participant_ids:
            return
        ids = (
            (
                await self.session.execute(
                    select(Equivalent.id).where(Equivalent.code.in_(codes))
                )
            )
            .scalars()
            .all()
        )
        try:
            # 028 `F-028-28`: the perimeter's participants `FOR SHARE` first (the one order: participants -> lines);
            # each payment of the phase reads their status again under these locks (`_bind_payment`).
            await self._boundary.lock_participants(
                participant_ids, timeout_ms=MoneyBoundary.lock_budget_ms()
            )
            await self._boundary.lock_lines_among(
                ids, participant_ids, timeout_ms=MoneyBoundary.lock_budget_ms()
            )
        except DBAPIError as exc:
            if (
                _payment_db_sqlstate(exc) == "55P03"
            ):  # the bounded wait (019's advisory budget, restored)
                raise asyncio.TimeoutError(
                    "Payment staged line lock timed out"
                ) from exc
            raise _classify_payment_db_error(exc) from exc

    @staticmethod
    def _checked_without_sql(request: PaymentCreateRequest) -> "tuple[Decimal, str]":
        """What a payment request is refused for before any statement: the amount, the equivalent code, the `tx_id`.

        Returns the parsed amount and the validated `tx_id`. One definition, run twice on the API path: by
        `_pay_attempt` BEFORE the attempt takes its connection (035 A10 fix-delta - a request refused here must not
        check a connection out, nor wait for an exhausted pool to be told so), and by `execute()` as its first
        act, for every caller. The statements are the ones `execute()` had, in their order, with its metric.
        """

        try:
            # Storage-capacity door (012 / F-012-1).  Deliberately the FIRST thing done
            # with the request: the signature is taken over `request.amount`
            # verbatim further down (`payload` / `verify_signature` in `execute()`), so an amount
            # the ledger cannot hold must never become a signed obligation - and the
            # rounds-to-zero case must not reach the positivity CHECK, where it used to
            # escape as HTTP 500 E010 instead of a 400 naming the amount.
            amount = parse_money_amount(
                request.amount, field="amount", require_positive=True
            )
        except BadRequestException:
            # Preserve existing metrics semantics for invalid user input.
            _count_payment("create", "bad_request")
            raise

        validate_equivalent_code(request.equivalent)

        # Mandatory idempotency key (client-generated).
        return amount, validate_tx_id(request.tx_id)

    async def execute(
        self,
        sender_id: uuid.UUID,
        request: PaymentCreateRequest,
        *,
        require_signature: bool,
        allowed_participant_pids: "AbstractSet[str] | None" = None,
        deadline: float | None = None,
        use_shared_routing_cache: bool = True,
        record_refusal: bool = True,
        emit_start: bool = True,
        release_before_routing: bool = False,
        attempt_state: "_PaymentAttempt | None" = None,
    ) -> StagedPaymentResult:
        """Execute a payment INSIDE THE CALLER'S TRANSACTION; it commits nothing.

        `attempt_state` (035 A11; only `pay()` passes it): the state this call works on instead of a new empty
        one - `_pay_attempt`'s, which carries the identity of an earlier admission of the same request. Every
        other caller gets a new empty state, as before.

        The caller's transaction is not rolled back either, with one deliberate exception:
        `release_before_routing=True` (set only by `pay()` for a session it opened itself) rolls the
        session back once, before the route is built - at that point the transaction has written
        nothing, and freeing its pooled connection keeps the route reader from starving the pool. It
        has no effect on a session bound to a connection.

        Programme 019 stages 3-4 (`specs/019-payment-one-transaction/spec.md`, "Контракт исполнения").
        Steps: validation and idempotency (a stored row answers with its stored result or a 409),
        the best-effort stop/hold pre-check, routing, ADMISSION, and then THE PAYMENT OPERATION - one
        savepoint opened before the `Transaction` is added, around DIRECT EXECUTION (stage 4,
        `_run_payment_operation`): the row inserted `COMMITTED`, the line locks of every pair
        (027 stage 2), the capacity of every segment, the stop/hold `FOR SHARE`, the pre-state, the envelope with the
        declared intent, the book with its own savepoint, `check_payment_delta`, the trust-limit and
        symmetry checks, the integrity audit row. No intermediate payment state is written. Nothing of
        it is visible to another transaction before the caller commits, and a failure inside it rolls
        ALL of it back.

        Nesting: caller's transaction -> payment operation savepoint -> the book's savepoint. A transaction-level conflict (40001, 40P01, the book's
        `DebtVersionConflict`) is PROPAGATED as `RetryablePaymentConflictException`: a deadlock aborts the
        whole transaction and its line locks belong to it, so only the owner of the whole transaction
        can retry it - `pay()` for the API, the money-phase replay for the simulator.

        `record_refusal` (the staged default): a failure is settled here, for a caller that owns the
        transaction (`_settle_staged_failure`) - a definitive refusal after admission is written
        `ABORTED` into the caller's transaction and RETURNED as a structured result, an identity
        collision is resolved, a transaction left unusable raises `PaymentTransactionUnusable` (019
        `T1905`, `T1912`). `pay()` turns it off: every failure is raised with `self._attempt` describing
        it, and `pay()` settles it after rolling the attempt back.
        `deadline` (an event-loop time) bounds the call instead of `PAYMENT_TOTAL_TIMEOUT_SECONDS`.

        ROUTING (027 stage 1): the route is a HINT, from the shared cache (`use_shared_routing_cache`) or built in
        a read transaction of its own, closed before the payment operation begins (`_build_route_graph`); this
        transaction never reads the whole equivalent. The replay answer above comes first: a stored `tx_id` is
        answered without routing.

        Returns the result and the post-commit effects, which only the caller may apply, once, after
        its commit.
        """
        if emit_start:
            _count_payment("create", "start")
        attempt = self._attempt = (
            attempt_state if attempt_state is not None else _PaymentAttempt()
        )

        # The checks that need no database (`_checked_without_sql`): deliberately the FIRST thing this method does
        # with the request.
        amount, tx_id_str = self._checked_without_sql(request)

        # The capacity read and the one-direction rule of the flows below hold under concurrency only at
        # READ COMMITTED behind the line locks (027 stage 2; 019 `T1907` required SERIALIZABLE). The FIRST
        # statement of the payment in this transaction, so a refusal comes before admission and before any
        # write (no row, nothing to record) and the caller's transaction is left as it was.
        await MoneyBoundary.require_read_committed(self.session, writer="payment")

        # 1. Validation
        sender = await self.session.get(Participant, sender_id)
        if not sender:
            _count_payment("create", "not_found")
            raise NotFoundException("Sender not found")

        if require_signature:
            if not isinstance(request.signature, str) or not request.signature:
                _count_payment("create", "bad_request")
                raise InvalidSignatureException(
                    "Missing signature", details={"reason": "invalid_signature"}
                )

        receiver = (
            await self.session.execute(
                select(Participant).where(Participant.pid == request.to)
            )
        ).scalar_one_or_none()
        if not receiver:
            _count_payment("create", "not_found")
            raise NotFoundException(
                f"Receiver {request.to} not found",
                details={"reason": "recipient_not_found"},
            )

        if sender.id == receiver.id:
            _count_payment("create", "bad_request")
            raise BadRequestException(
                "Cannot pay to yourself", details={"reason": "self_payment"}
            )

        equivalent = (
            await self.session.execute(
                select(Equivalent).where(Equivalent.code == request.equivalent)
            )
        ).scalar_one_or_none()
        if not equivalent:
            _count_payment("create", "not_found")
            raise NotFoundException(
                f"Equivalent {request.equivalent} not found",
                details={"reason": "equivalent_not_found"},
            )

        # A rolled-back savepoint may expire the session identity map. Keep the validated wire identifiers as plain
        # values so result construction never triggers implicit async ORM IO.
        sender_pid = str(sender.pid)
        receiver_pid = str(receiver.pid)
        equivalent_id = equivalent.id
        equivalent_code = str(equivalent.code)
        equivalent_precision = int(equivalent.precision)

        # Signature payload (canonical JSON) is part of the API contract for MVP.
        # IMPORTANT: it must include tx_id and must exclude the `signature` field itself.
        payload: dict = {
            "tx_id": tx_id_str,
            "to": request.to,
            "equivalent": request.equivalent,
            "amount": request.amount,
        }
        if request.description is not None:
            payload["description"] = request.description
        if request.constraints is not None:
            payload["constraints"] = request.constraints.model_dump(exclude_unset=True)

        message = canonical_json(payload)

        if require_signature:
            # Signature validation (proof-of-possession + binding of request fields).
            try:
                verify_signature(sender.public_key, message, request.signature)
            except Exception:
                _count_payment("create", "invalid_signature")
                raise InvalidSignatureException(
                    "Invalid signature", details={"reason": "invalid_signature"}
                )

        # Idempotency: same tx_id + same canonical payload => return same result.
        # same tx_id + different canonical payload => 409.
        request_fingerprint = hashlib.sha256(message).hexdigest()
        attempt.tx_id = tx_id_str
        attempt.fingerprint = request_fingerprint
        attempt.sender_id = sender_id
        attempt.allowed_participant_pids = allowed_participant_pids
        existing_tx = (
            await self.session.execute(
                select(Transaction).where(Transaction.tx_id == tx_id_str)
            )
        ).scalar_one_or_none()
        if existing_tx is not None:
            stored = self._resolve_existing_payment(
                existing_tx,
                sender_id=sender_id,
                request_fingerprint=request_fingerprint,
                allowed_participant_pids=allowed_participant_pids,
            )
            return StagedPaymentResult(
                result=stored,
                post_commit_effects=None,
                refusal=_public_error_of_stored(stored),
            )

        # 028 `F-028-23` (owner В-4): an amount finer than the equivalent's step is refused, never rounded. Best
        # effort here, after the idempotency decision; the binding phase checks every declared flow again.
        try:
            require_money_step(
                amount, precision=equivalent.precision, equivalent=equivalent_code
            )
        except BadRequestException:
            _count_payment("create", "bad_request")
            raise

        # T1544: a deactivated equivalent takes no new payment. Best effort, on the row loaded above
        # and AFTER the idempotency decision, so a replay of an already-accepted tx_id still answers
        # with its stored result. It is not the binding check - that one is at commit, behind the
        # line locks and `FOR SHARE` (`MoneyBoundary.refuse_inactive_equivalents`) - and it
        # deliberately does not lock: forbidding an admitted payment to proceed after the PATCH returns
        # would be a stronger rule than this task's.
        if not equivalent.is_active:
            _count_payment("create", "conflict")
            raise MoneyBoundary.inactive_equivalent_conflict([equivalent_code])
        # Step 5c (`T1546`): the integrity hold, on the same row, with the same best-effort standing -
        # the binding read is the commit's. After the operator stop, so one reason per refusal.
        if equivalent.integrity_hold_result_id is not None:
            _count_payment("create", "conflict")
            raise MoneyBoundary.integrity_hold_conflict([equivalent_code])

        # 2. Routing
        tx_uuid = uuid.uuid4()

        # Effective routing constraints (signed client request is the source of truth;
        # hub settings may cap it from above).
        client_constraints: PaymentConstraints | None = request.constraints

        multipath_enabled = settings.FEATURE_FLAGS_MULTIPATH_ENABLED

        server_max_hops = int(settings.ROUTING_MAX_HOPS or 6)
        server_max_paths = int(settings.ROUTING_MAX_PATHS or 3)
        if not multipath_enabled:
            server_max_paths = 1

        server_timeout_ms = int(settings.ROUTING_PATH_FINDING_TIMEOUT_MS or 500)

        def _effective_int(*, client_value: int | None, server_default: int) -> int:
            if client_value is None:
                return int(server_default)
            return int(min(int(client_value), int(server_default)))

        effective_max_hops = _effective_int(
            client_value=(client_constraints.max_hops if client_constraints else None),
            server_default=server_max_hops,
        )
        effective_max_paths = _effective_int(
            client_value=(client_constraints.max_paths if client_constraints else None),
            server_default=server_max_paths,
        )
        effective_timeout_ms = _effective_int(
            client_value=(
                client_constraints.timeout_ms if client_constraints else None
            ),
            server_default=server_timeout_ms,
        )

        effective_avoid: list[str] | None = None
        if client_constraints is not None and client_constraints.avoid:
            effective_avoid = [
                str(x) for x in client_constraints.avoid if isinstance(x, str) and x
            ]

        routing_timeout_s = float(max(1, effective_timeout_ms)) / 1000.0
        prepare_timeout_s = float(settings.PREPARE_TIMEOUT_SECONDS or 3)
        commit_timeout_s = float(settings.COMMIT_TIMEOUT_SECONDS or 5)
        total_timeout_s = float(settings.PAYMENT_TOTAL_TIMEOUT_SECONDS or 10)

        routing_stage: str | None = None
        try:
            async with _payment_deadline(deadline, total_timeout_s):
                # 027 stage 1 (F-027-4): the graph build is bounded by the payment's deadline, not by the routing
                # budget, which bounds only the path search below; a timeout of either is logged by its stage.
                # §15 review of stage 1, #1: with `release_before_routing` (`pay()` owns the session) the
                # transaction and its reads above wrote nothing - end it
                # and free its pooled connection before the route reader takes one (else attempts waiting for a
                # leader's build hold the pool it needs); the money attempt below is a fresh, re-guarded transaction.
                released = release_before_routing and isinstance(
                    self.session.bind, AsyncEngine
                )
                if released:
                    await self.session.rollback()
                routing_stage = "build"
                await self._build_route_graph(
                    equivalent_code, cached=use_shared_routing_cache
                )
                routing_stage = "search"

                # The route is chosen from the graph, so the perimeter has to be applied
                # here -- after the graph is built (and possibly served from the shared
                # cache), before a route is picked.
                if allowed_participant_pids is not None:
                    if not allowed_participant_pids:
                        # An empty perimeter admits nobody.  `_run_scoped_pids_or_none`
                        # returns exactly that when the perimeter cannot be established, and
                        # treating it as "no restriction" would be a literal return of
                        # `F-009-1`.
                        raise RoutingException(
                            insufficient_capacity=False, details={"reason": "no_route"}
                        )
                    self._confine_router_to_perimeter(
                        self.router, allowed_participant_pids
                    )

                try:
                    routes_found = await asyncio.wait_for(
                        asyncio.to_thread(
                            self.router.find_flow_routes,
                            sender_pid,
                            receiver_pid,
                            amount,
                            max_hops=effective_max_hops,
                            max_paths=effective_max_paths,
                            timeout_ms=effective_timeout_ms,
                            avoid_participants=effective_avoid,
                        ),
                        timeout=routing_timeout_s,
                    )
                except asyncio.TimeoutError:
                    _log_routing_timeout("search", equivalent_code)
                    raise TimeoutException("Routing timed out")
                except TimeoutException:  # the search's own deadline, inside the router
                    _log_routing_timeout("search", equivalent_code)
                    raise
                routing_stage = None

                if not routes_found:
                    # A cached graph may understate a capacity freed since (no money commit drops it): one
                    # re-route on a fresh graph is `pay()`'s to take (027 stage 1); a fresh "no route" is final.
                    attempt.reroutable = self.router.from_cache
                    # 028 `F-028-42`: how much this payer can send the payee now, for the client's text (owner В-6).
                    available = Decimal(
                        (
                            await asyncio.to_thread(
                                self.router.calculate_max_flow, sender_pid, receiver_pid
                            )
                        ).max_amount
                    )
                    # §15 review `T2992`: code, reason and the metric label agree - nothing can be sent is `E001`.
                    reason = "insufficient_capacity" if available > 0 else "no_route"
                    _count_payment("create", "routing_failed")
                    _count_routing_failure(reason)
                    raise RoutingException(
                        "No route found with sufficient capacity",
                        insufficient_capacity=available > 0,
                        details={
                            "reason": reason,
                            "max_available": to_money_str(
                                available, equivalent_precision
                            ),
                        },
                    )

                # Postcondition, and not a formality: the narrowing above and this check
                # fail independently, so either alone would let the route-level test pass.
                # It also covers the receiver, whom `_create_payment_impl` resolves from the
                # global participant table (`:448-451`) rather than from the perimeter.
                if allowed_participant_pids is not None:
                    escaped = {
                        pid
                        for path, _amount in routes_found
                        for pid in path
                        if pid not in allowed_participant_pids
                    }
                    if escaped:
                        logger.error(
                            "event=payment.route_escaped_perimeter pids=%s",
                            sorted(escaped),
                        )
                        raise RoutingException(
                            insufficient_capacity=False, details={"reason": "no_route"}
                        )

                routes_payload = [
                    {"path": path, "amount": str(route_amount)}
                    for path, route_amount in routes_found
                ]
                if released:
                    await MoneyBoundary.require_read_committed(
                        self.session, writer="payment"
                    )

                # 3-5. THE PAYMENT OPERATION (019 stages 3-4). The `Transaction` insert (`COMMITTED`),
                # the locks, the capacity, the envelope, the book and the checks run inside ONE
                # savepoint of the caller's transaction, opened BEFORE the row is added to the session
                # (see `_open_operation_savepoint`). A failure anywhere in it rolls the whole operation
                # back - no row or debt of this attempt survives in the caller's transaction - and only
                # then is the refusal recorded, if this call records refusals (`record_refusal`).
                attempt.row = {
                    "id": tx_uuid,
                    "tx_id": tx_id_str,
                    "idempotency_key": None,
                    "type": "PAYMENT",
                    "initiator_id": sender_id,
                    "payload": {
                        "from": sender_pid,
                        "to": receiver_pid,
                        "amount": str(amount),
                        "equivalent": equivalent_code,
                        "routes": routes_payload,
                        "idempotency": {
                            "key": tx_id_str,
                            "fingerprint": request_fingerprint,
                        },
                    },
                }
                # THE LOGICAL ADMISSION POINT (spec, "Допуск", `FORK-5`): routing and the stop/hold
                # pre-check passed and the binding phase begins. From here on a definitive failure of
                # this request is recorded `ABORTED`; before it, a refusal leaves no row. Since stage 4
                # there is no `NEW` row to mark it and none is needed: admission is this flag, carried
                # across `pay()`'s attempts by `_Admission` (same identity), never durable - where the
                # `INSERT` stands relative to it decides nothing.
                attempt.admitted = True
                operation = await self._open_operation_savepoint()
                try:
                    await self._run_payment_operation(
                        attempt,
                        routes_found=routes_found,
                        amount=amount,
                        equivalent_id=equivalent_id,
                        prepare_timeout_s=prepare_timeout_s,
                        commit_timeout_s=commit_timeout_s,
                    )
                    await operation.commit()
                except BaseException as exc:
                    await self._abandon_operation(operation, exc)
                    raise
        except BaseException as exc:
            if routing_stage == "build" and isinstance(exc, asyncio.TimeoutError):
                _log_routing_timeout("build", equivalent_code)
            if record_refusal:
                # Staged: the caller owns the transaction, and the outcome goes back through its
                # savepoint as a RESULT (`_settle_staged_failure`).
                return await self._settle_staged_failure(attempt, exc)
            # 035 A10: the pool's own timeout (the route reader's checkout, or this session's re-acquisition after
            # routing, when `DB_POOL_TIMEOUT_SECONDS` runs out before the payment's deadline) is the same refusal
            # as the deadline's - it used to leave as a raw `sqlalchemy.exc.TimeoutError`, answered 500/E010.
            if isinstance(exc, (asyncio.TimeoutError, PoolTimeoutError)):
                if attempt.admitted:
                    attempt.refusal = (
                        "Payment timeout",
                        ErrorCode.E007.value,
                        {},
                        "timeout_abort",
                    )
                raise TimeoutException("Payment timed out") from exc
            raise

        # Fetch server timestamps (created_at/updated_at) explicitly.
        # IMPORTANT: with SQLAlchemy AsyncSession, accessing expired ORM attributes may
        # trigger implicit IO and raise MissingGreenlet. Avoid relying on identity-map
        # instances here.
        created_at = None
        committed_at = None
        tx_row = (
            await self.session.execute(
                select(
                    Transaction.state, Transaction.created_at, Transaction.updated_at
                ).where(Transaction.id == tx_uuid)
            )
        ).one_or_none()
        if tx_row is not None:
            state, created_at, updated_at = tx_row
            if state == "COMMITTED":
                committed_at = updated_at

        routes = [
            PaymentRoute(path=path, amount=str(route_amount))
            for path, route_amount in routes_found
        ]
        result = PaymentResult(
            tx_id=tx_id_str,
            status="COMMITTED",
            **{"from": sender_pid},
            to=receiver_pid,
            equivalent=equivalent_code,
            amount=str(amount),
            routes=routes,
            created_at=created_at,
            committed_at=committed_at,
        )
        # Post-commit effects are the CALLER's: they are valid only after its transaction commits,
        # and `apply_once` publishes them - including `PAYMENT_EVENTS_TOTAL{commit,success}` - once
        # (019 stage 3, `FORK-9`). Nothing here counts a success: this transaction may still roll
        # back.
        effects = PaymentPostCommitEffects(
            equivalent=equivalent_code,
            # 027 stage 1: a money commit leaves the route cache in place (it ages out by its TTL; the core's
            # final check re-reads every pair) - only topology edits drop it.
            invalidate_routing_cache=False,
            include_engine_success_metrics=True,
        )
        return StagedPaymentResult(
            result=result, post_commit_effects=effects, written_here=True
        )

    async def _build_route_graph(self, equivalent_code: str, *, cached: bool) -> None:
        """The route graph: from the shared cache, or built in a short `READ COMMITTED READ ONLY` transaction on a
        connection of its own, opened only to build and closed before the payment operation (027 stage 1,
        F-027-1). The route is a hint - the core's final check re-reads each pair - so it needs no snapshot, and a
        SERIALIZABLE reader of every line and debt of the equivalent made every two payments conflict. Not a money
        writer: `require_serializable` does not apply. A fresh build (`cached=False`, the one re-route) refreshes the
        shared cache. A session bound to one connection (a test's outer transaction) has no other connection: it
        routes on itself and never refreshes the cache."""

        bind = self.session.bind
        if not isinstance(bind, AsyncEngine):
            if cached:
                await self.router.build_graph(equivalent_code, use_shared_cache=True)
            else:
                await self.router.build_graph(equivalent_code, use_shared_cache=False)
            return

        @asynccontextmanager
        async def reader():
            async with bind.connect() as connection:
                await connection.execution_options(
                    isolation_level="READ COMMITTED", postgresql_readonly=True
                )
                async with AsyncSession(
                    bind=connection, autoflush=False, expire_on_commit=False
                ) as session:
                    yield session

        await self.router.build_graph(
            equivalent_code, use_shared_cache=cached, refresh=not cached, reader=reader
        )

    async def _open_operation_savepoint(self):
        """The payment operation's savepoint, opened for real before anything of it is added.

        Two SQLAlchemy behaviours make the order load-bearing. `begin_nested()` FLUSHES pending state
        before it begins, so a `Transaction` added before it would be written outside the savepoint;
        and the savepoint is LAZY - `SAVEPOINT` is emitted only when the nested transaction first
        procures its connection, so statements sent before that would land outside it too. Asking the
        session for its connection emits it now (the same device as `Book.operation`, `book.py`).
        """

        operation = await self.session.begin_nested()
        await self.session.connection()
        return operation

    async def _abandon_operation(self, operation, original: BaseException) -> None:
        """Roll the payment operation back; never raise over the original exception.

        A rollback that fails leaves this attempt's rows possibly in the transaction, so - as the book
        does for its own savepoint (`book.py`, `_abandon`) - the connection is invalidated: the server
        discards the transaction and a commit of it is impossible. Run to completion even under a
        caller's cancellation.
        """

        async def roll_back() -> None:
            # A flush that failed inside the operation DEACTIVATES it without closing it (`is_active`
            # is then False, yet the session refuses every statement until it is rolled back); so the
            # operation is rolled back while it is still the session's innermost transaction too.
            if (
                operation.is_active
                or operation.sync_transaction
                is self.session.sync_session.get_nested_transaction()
            ):
                await operation.rollback()

        failure = await _drain_payment_cleanup(roll_back)
        if failure is None or isinstance(failure, asyncio.CancelledError):
            return
        logger.error(
            "event=payment.operation_rollback_failed tx_id=%s error_type=%s",
            str(getattr(self._attempt, "tx_id", None)),
            type(failure).__name__,
        )
        original.add_note(
            f"payment operation: ROLLBACK TO SAVEPOINT failed ({type(failure).__name__}); the "
            f"connection is invalidated so this transaction cannot commit"
        )
        self._attempt.operation_left_unrolled = True
        try:
            connection = await self.session.connection()
            await connection.invalidate()
            return
        except (
            BaseException
        ) as exc:  # noqa: BLE001 - attached to the original, never raised over it
            original.add_note(
                f"payment operation: invalidating the connection failed as well: {exc!r}"
            )
        try:
            connection = await self.session.connection()
            connection.sync_connection.connection.driver_connection.terminate()
        except (
            BaseException
        ) as exc:  # noqa: BLE001 - attached to the original, never raised over it
            original.add_note(
                f"payment operation: terminating the driver connection failed too ({exc!r}); the "
                f"transaction may still be open and MUST NOT be committed"
            )

    async def _run_payment_operation(
        self,
        attempt: "_PaymentAttempt",
        *,
        routes_found,
        amount,
        equivalent_id,
        prepare_timeout_s: float,
        commit_timeout_s: float,
    ) -> None:
        """DIRECT EXECUTION (019 stage 4, `T1906`), all inside the operation savepoint the caller opened.

        The `Transaction` row is inserted `COMMITTED` - there is no intermediate payment state any more,
        neither written nor visible: the row exists only inside this savepoint, and a failure anywhere
        below rolls it back together with the money, so a `COMMITTED` row without its money never reaches
        the caller's commit. Then, in this order:

        1. THE BINDING PHASE (`_bind_payment`, log/metric phase name `prepare`): the line locks
           of every pair (027 stage 2), the capacity of every segment - yielding the
           DECLARATION, the immutable intent (validated ordered route segments and amounts).
        2. THE MONEY (`_apply_payment`, phase name `commit`): the operator stop/hold `FOR SHARE`, the
           authoritative pre-state of both directions of every pair (`_read_payment_prestate`), the v2
           envelope carrying the declaration and the pre-state - BEFORE the first debt write - the book's
           flows, and inside the same rollback boundary `check_payment_delta`, `check_debt_growth`,
           `check_debt_symmetry` and the integrity audit row.

        A refusal sets `attempt.refusal` - what the payment would be terminalized with - and raises; it
        never writes here, because whatever it wrote would be rolled back with the operation.
        """

        tx_id_str = str(attempt.tx_id)
        new_tx = Transaction(**attempt.row, state="COMMITTED")
        self.session.add(new_tx)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            # A concurrent request inserted the same `tx_id` and committed first: THE identity
            # collision, answered by the identity resolver after the operation savepoint is rolled back
            # (`pay()` / `_settle_staged_failure`). Only `transactions_tx_id_key` is that collision; any
            # other integrity error of this insert is an ordinary failure (spec: no broad 23505 retry).
            attempt.identity_collision = _is_tx_id_collision(exc)
            raise
        except DBAPIError as exc:
            public_error = _classify_payment_db_error(exc)
            if not isinstance(public_error, RetryablePaymentConflictException):
                raise
            # A serialization failure or a stale snapshot belongs to the whole transaction; its
            # owner retries it on a fresh one (`pay()` for the API, the money-phase replay for the
            # simulator).
            raise public_error from exc

        if len(routes_found) == 1:
            routes = [(list(routes_found[0][0]), amount)]
        else:
            routes = [(list(path), route_amount) for path, route_amount in routes_found]

        # The row-lock waits inside the operation are bounded by the payment's own deadlines (`wait_for` below),
        # not by `SET LOCAL lock_timeout`, which would outlive this savepoint and become the timeout policy of the
        # caller's later statements.
        # 1. The binding phase.
        try:
            declaration = await asyncio.wait_for(
                self._bind_payment(
                    tx_id_str,
                    routes,
                    equivalent_id,
                    payer=attempt.row["payload"]["from"],
                    payee=attempt.row["payload"]["to"],
                    amount=Decimal(amount),
                ),
                timeout=prepare_timeout_s,
            )
        except asyncio.TimeoutError:
            raise
        except Exception as e:
            # 027 stage 1: the final check refused a capacity the (possibly stale) graph offered.
            attempt.reroutable = (
                isinstance(e, RoutingException) and e.code == ErrorCode.E002.value
            )
            logger.error(
                "event=payment.prepare_failed tx_id=%s error_type=%s",
                tx_id_str,
                type(e).__name__,
            )
            _count_payment("prepare", "error")
            _refuse_attempt(attempt, e, "prepare_nested_abort")

        # 2. The money.
        try:
            await asyncio.wait_for(
                self._apply_payment(declaration, payload=dict(attempt.row["payload"])),
                timeout=commit_timeout_s,
            )
        except asyncio.TimeoutError:
            raise
        except Exception as e:
            logger.error(
                "event=payment.commit_failed tx_id=%s error_type=%s",
                tx_id_str,
                type(e).__name__,
            )
            _count_payment("commit", "error")
            _refuse_attempt(attempt, e, "commit_nested_abort")

    async def _bind_payment(
        self,
        tx_id: str,
        routes: "list[tuple[list[str], Decimal]]",
        equivalent_id: uuid.UUID,
        *,
        payer: str,
        payee: str,
        amount: Decimal,
    ) -> "PaymentDeclaration":
        """The binding phase: the line locks of every pair of every route, then the capacity of every segment.

        027 stage 2 (`app/core/money_boundary.py`): every non-closed line of every pair the routes cross, both
        directions, `FOR UPDATE` in one statement in `trust_lines.id` order - BEFORE the first debt read - and
        only then the capacity of each segment, read after the locks: the limit of the receiver's active line
        to the sender and both directions of the pair's debt. A concurrent payment over a shared pair waits for
        this one and then reads what it committed; disjoint pairs do not meet. Several routes of THIS payment
        over one segment are summed (`local_reserved`).

        Refused with `RoutingException` (`E002`, `details` with `available`, `needed`, `reserved`) when a
        segment cannot carry its amount - after admission, so a definitive refusal (spec, "Допуск").

        THE ROUTES CARRY THE REQUEST (030 `F-030-2`), checked first, before any lock or write: every route runs
        from `payer` to `payee`, and the routes together move exactly `amount` out of the payer, into the payee
        and through nobody else. Routes that do not are a router defect - the core does not trust what it was
        handed - and refused as an internal error, never executed as declared.
        """

        pids: set[str] = set()
        for path, route_amount in routes:
            if route_amount <= 0:
                raise GeoException("Route amount must be positive")
            if len(path) < 2:
                raise GeoException("Route path must include at least 2 participants")
            pids.update(path)
        if why := routes_do_not_carry(routes, payer=payer, payee=payee, amount=amount):
            logger.error(
                "event=payment.routes_do_not_carry_the_request tx_id=%s why=%s",
                tx_id,
                why,
            )
            raise GeoException(f"Routes do not carry the payment request: {why}")
        participants = {
            str(pid): participant_id
            for participant_id, pid in (
                await self.session.execute(
                    select(Participant.id, Participant.pid).where(
                        Participant.pid.in_(pids)
                    )
                )
            ).all()
        }
        if len(participants) != len(pids):
            logger.error(
                "event=payment.route_participants_missing pids=%s",
                sorted(pids - set(participants)),
            )
            raise GeoException("Route participants not found")
        # 028 `F-028-28` (owner В-1): every participant of every route - payer, payee, each hop - `FOR SHARE` BEFORE
        # the lines, in `participants.id` order, its status read by that statement: a suspended one carries nothing.
        await self._boundary.refuse_suspended_participants(participants.values())
        self._locked_lines = await self._boundary.lock_pair_lines(
            {
                (equivalent_id, participants[u], participants[v])
                for path, _ in routes
                for u, v in zip(path, path[1:])
            }
        )
        # 028 `F-028-23` (owner В-4): no declared flow finer than the equivalent's step - whatever route the router
        # handed over (a forced or stale split included). See `_step` for why a plain read is enough.
        code, precision = await self._step(equivalent_id)
        for _path, route_amount in routes:
            require_money_step(
                Decimal(route_amount), precision=precision, equivalent=code
            )
        step = money_step(precision)

        # `reserved` is what EARLIER ROUTES OF THIS PAYMENT already claim on a segment (multipath over one
        # edge); no other transaction reserves anything (019 stage 5, `T1909`).
        local_reserved: dict[tuple[uuid.UUID, uuid.UUID], Decimal] = {}
        declared_routes: list[tuple[DeclaredFlow, ...]] = []
        pid_of = {participant_id: pid for pid, participant_id in participants.items()}
        for path, route_amount in routes:
            segments: list[DeclaredFlow] = []
            hop_rules: dict[tuple[str, str], tuple[frozenset[str], frozenset[str]]] = {}
            for sender_pid, receiver_pid in zip(path, path[1:]):
                sender_id = participants[sender_pid]
                receiver_id = participants[receiver_pid]
                available, lines = await self._segment(
                    sender_id, receiver_id, equivalent_id, step
                )
                hop_rules[(sender_pid, receiver_pid)] = pair_rules(
                    (pid_of[owner_id], policy) for owner_id, _limit, policy, *_ in lines
                )
                reserved = local_reserved.get((sender_id, receiver_id), Decimal("0"))
                if available < (route_amount + reserved):
                    raise RoutingException(
                        f"Insufficient capacity between {sender_pid} and {receiver_pid}. "
                        f"Available: {available}, Needed: {route_amount}, Reserved: {reserved}",
                        insufficient_capacity=True,
                        details={
                            "reason": "insufficient_capacity",
                            # 029 F-029-5: the equivalent's step, as `max_available` of the routing refusal.
                            "available": to_money_str(available, precision),
                            "needed": to_money_str(route_amount, precision),
                            "reserved": to_money_str(reserved, precision),
                            "from": sender_pid,
                            "to": receiver_pid,
                        },
                    )
                local_reserved[(sender_id, receiver_id)] = (
                    local_reserved.get((sender_id, receiver_id), Decimal("0"))
                    + route_amount
                )
                segments.append(
                    DeclaredFlow(
                        from_id=sender_id,
                        to_id=receiver_id,
                        amount=Decimal(route_amount),
                        equivalent_id=equivalent_id,
                    )
                )
            # The router's policy rule again, on lines read here: a route handed to the core is not trusted.
            if why := route_breaks_policy(list(path), lambda u, v: hop_rules[(u, v)]):
                raise RoutingException(
                    f"Route breaks a trust line policy: {why}",
                    insufficient_capacity=False,
                    details={"path": list(path), "reason": "policy", "rule": why},
                )
            declared_routes.append(tuple(segments))
        return PaymentDeclaration(tx_id=tx_id, routes=tuple(declared_routes))

    async def _segment_capacity(
        self,
        *,
        sender_id: uuid.UUID,
        receiver_id: uuid.UUID,
        equivalent_id: uuid.UUID,
    ) -> Decimal:
        """The available capacity of one flow edge, read on the committed state behind the pair's line locks."""

        return (await self._segment(sender_id, receiver_id, equivalent_id))[0]

    async def _segment(
        self, sender_id, receiver_id, equivalent_id, step=None
    ) -> "tuple[Decimal, list]":
        """Capacity of one hop and its pair's active lines `(owner_id, limit, policy, ...)`: the core's FINAL check.

        Read AFTER `_bind_payment` locked every non-closed line of the pair `FOR UPDATE` (027 stage 2; until then
        `FOR SHARE` here, 024 `T2415.3`, and SERIALIZABLE): a line change committed before the lock is read, a
        later one waits for this payment - which may also close a line (`Book`'s completion UPDATEs a requested
        one). A pair holding a requested close (026 `T2603.1`, В2) carries only what shrinks its debt
        (`pending_pair_capacity`). Not the router's nor `/balance`'s. Order: pair lines -> equivalent row
        `FOR SHARE` -> debts."""

        pair = {sender_id, receiver_id}
        # ONLY the rows this payment locked (027 stage 2, §15 P1): a line created after the lock does not exist here.
        locked = self._locked_lines
        if (
            locked is None
        ):  # a direct call outside the binding phase locks the pair itself
            locked = await self._boundary.lock_pair_lines(
                [(equivalent_id, sender_id, receiver_id)]
            )
        step = (
            step
            if step is not None
            else money_step((await self._step(equivalent_id))[1])
        )
        lines = [
            row
            for row in locked
            if row.equivalent_id == equivalent_id
            and row.status == "active"
            and {row.from_participant_id, row.to_participant_id} == pair
        ]
        rows = lines  # 028 `F-028-29`: a requested close leaves its line `active`, limit 0 (no `frozen` any more)
        receiver_owes = await self._debt_amount(receiver_id, sender_id, equivalent_id)
        sender_owes = await self._debt_amount(sender_id, receiver_id, equivalent_id)
        limit = next(
            (limit for owner, limit, *_ in lines if owner == receiver_id), None
        )
        capacity = pair_capacity(
            line_limit=limit,
            payer_owes=sender_owes,
            payee_owes=receiver_owes,
            pair_has_active_line=bool(lines),
        )
        if any(row.close_requested_at is not None for row in rows):
            capacity = pending_pair_capacity(
                capacity, payee_owes=receiver_owes, step=step
            )
        return capacity, list(lines)

    async def _step(self, equivalent_id: uuid.UUID) -> tuple[str, int]:
        """`(code, precision)` of the equivalent (028 `F-028-23`). A plain read, NOT the stop's row lock (which the
        money phase takes, T1544 - taking it here made a stop arriving after the binding wait for the payment): a
        payment crosses lines of the equivalent, and the admin refuses to lower the precision of an equivalent that
        has any line (`F-028-25`), so the step read here can only have become finer - and an amount or a bound in
        the coarser step is a multiple of the finer one."""

        row = (
            await self.session.execute(
                select(Equivalent.code, Equivalent.precision).where(
                    Equivalent.id == equivalent_id
                )
            )
        ).one_or_none()
        return (str(row[0]), int(row[1])) if row is not None else ("?", 8)

    async def _debt_amount(
        self, debtor_id: uuid.UUID, creditor_id: uuid.UUID, equivalent_id: uuid.UUID
    ) -> Decimal:
        value = (
            await self.session.execute(
                select(Debt.amount).where(
                    Debt.debtor_id == debtor_id,
                    Debt.creditor_id == creditor_id,
                    Debt.equivalent_id == equivalent_id,
                )
            )
        ).scalar_one_or_none()
        return value if value is not None else Decimal("0")

    async def _apply_payment(
        self, declaration: "PaymentDeclaration", *, payload: dict
    ) -> None:
        """The money: stop/hold, pre-state, the envelope BEFORE the first debt write, the flows, the checks.

        WHERE THE STOP IS READ. After every lock of the binding phase and immediately before the
        pre-state and the envelope - the place the engine's commit read it. `FOR SHARE` holds through
        the caller's commit, so a deactivating PATCH either waits for this payment or this read waits for
        the PATCH, reads the committed row (READ COMMITTED, 027 stage 2: no snapshot older than the lock, so
        no 40001 on this path) and the payment refuses (`MoneyBoundary.refuse_inactive_equivalents`).

        THE ENVELOPE AND ITS INTENT (`FORK-8`). `Book.operation` INSERTs and flushes the envelope at open,
        so it is on this connection before `Book` writes the first debt: a payment's statement of what it
        is about to do exists before it does any of it. The intent is the DECLARATION - built by
        `_bind_payment` from the validated routes, never from applied effects, journal entries or final
        debts - plus the pre-state read here. An intent read back from the result could not disagree
        with it, and being able to disagree is the entire reason it is recorded (criterion (b)).

        THE CHECKS (`FORK-9`), after the writes and a flush, inside the operation's rollback boundary:
        `check_payment_delta` against the declared flows, `check_debt_growth` and `check_debt_symmetry`
        over the affected pairs (`Book.post` replaces none of them). Their refusal raises and the
        operation savepoint rolls everything back, the `COMMITTED` row included. Then the integrity audit
        row per equivalent, TRANSACTIONALLY: a database error writing it propagates; any other failure of
        the audit is best-effort, as before.
        """

        session = self.session
        tx_id = declaration.tx_id
        equivalent_ids = declaration.equivalent_ids()

        await self._boundary.refuse_inactive_equivalents(equivalent_ids)

        prestate = await _read_payment_prestate(session, declaration.flows())

        async with Book.operation(
            session,
            operation_for(
                "PAYMENT",
                tx_id,
                tx_id=tx_id,
                intent=declaration.intent(prestate),
                scope_equivalent_ids=equivalent_ids,
                intent_equivalent_ids=equivalent_ids,
            ),
        ) as posting:
            participants_by_equivalent: dict[uuid.UUID, set[uuid.UUID]] = {}
            pairs_by_equivalent: dict[uuid.UUID, set[tuple[uuid.UUID, uuid.UUID]]] = {}
            flows_by_equivalent: dict[
                uuid.UUID, list[tuple[uuid.UUID, uuid.UUID, Decimal]]
            ] = {}
            for flow in declaration.flows():
                participants_by_equivalent.setdefault(flow.equivalent_id, set()).update(
                    (flow.from_id, flow.to_id)
                )
                pairs_by_equivalent.setdefault(flow.equivalent_id, set()).update(
                    ((flow.from_id, flow.to_id), (flow.to_id, flow.from_id))
                )
                flows_by_equivalent.setdefault(flow.equivalent_id, []).append(
                    (flow.from_id, flow.to_id, flow.amount)
                )

            # 027 stage 2: over the payment's own pairs - its locked rows - never every debt of a participant, which
            # a neighbour's commit on another pair changes under READ COMMITTED (a false `PAYMENT_DELTA_DRIFT`).
            net_positions_before = {
                eq_id: await self._boundary._snapshot_net_positions(
                    equivalent_id=eq_id,
                    participant_ids=participant_ids,
                    pairs=pairs_by_equivalent[eq_id],
                )
                for eq_id, participant_ids in participants_by_equivalent.items()
            }

            for flow in declaration.flows():
                await posting.apply(
                    PaymentFlow(
                        from_id=flow.from_id,
                        to_id=flow.to_id,
                        amount=flow.amount,
                        equivalent_id=flow.equivalent_id,
                    )
                )
            await session.flush()

            # The zero-sum call that once stood among these checks was removed by T1402 of programme
            # 014 (it could not fail); nothing replaces it here - the replacement invariant is 015's.
            from app.core.invariants import InvariantChecker

            # 026 `T2601`: the limit forbids GROWTH, checked against the prestate read above - never
            # re-read, and a directed debt the prestate does not name is an error, not a zero.
            before = {
                (
                    uuid.UUID(row["equivalent"]),
                    uuid.UUID(row["debtor"]),
                    uuid.UUID(row["creditor"]),
                ): Decimal(row["amount"])
                for row in prestate
            }
            checker = InvariantChecker(session)
            growth: dict[uuid.UUID, list[dict]] = {}
            for eq_id, pairs in pairs_by_equivalent.items():
                edges = {
                    (eq_id, debtor_id, creditor_id) for debtor_id, creditor_id in pairs
                }
                if missing := edges - before.keys():
                    raise RuntimeError(
                        f"payment {tx_id}: no prestate for {len(missing)} directed debt(s)"
                    )
                growth[eq_id] = await checker.check_debt_growth(
                    {edge: before[edge] for edge in edges}
                )
                await checker.check_debt_symmetry(
                    equivalent_id=eq_id, participant_pairs=list(pairs)
                )
                await self._boundary.check_payment_delta(
                    equivalent_id=eq_id,
                    flows=flows_by_equivalent.get(eq_id, []),
                    net_positions_before=net_positions_before.get(eq_id, {}),
                    pairs=pairs,
                )

            await self._write_integrity_audit(
                tx_id,
                payload=payload,
                equivalent_ids=list(pairs_by_equivalent),
                growth=growth,
            )

    async def _write_integrity_audit(
        self,
        tx_id: str,
        *,
        payload: dict,
        equivalent_ids: "list[uuid.UUID]",
        growth: "dict[uuid.UUID, list[dict]] | None" = None,
    ) -> None:
        """FIX-014: one `IntegrityAuditLog` row per equivalent, in THIS transaction - the operation's record.

        No full-equivalent check runs here (024 `T2413.2`): the row says so with `verification_passed =
        null`, empty checksums and `invariants_checked = {}`. What guards this payment are the checks above,
        over its own pairs, which raise; the whole equivalent is checked by the periodic checkpoint, by
        `POST /integrity/verify` and by the reconciliation.

        A database error propagates - swallowed, it would poison the live transaction and hide the
        SQLSTATE from the owner of the retries. Any other failure of one equivalent's audit is logged and
        skipped (best-effort, unchanged)."""

        participant_pids: set[str] = set()
        for key in ("from", "to"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                participant_pids.add(value)
        for route in payload.get("routes") or []:
            if not isinstance(route, dict) or not isinstance(route.get("path"), list):
                continue
            participant_pids.update(
                pid for pid in route["path"] if isinstance(pid, str) and pid
            )

        for eq_id in equivalent_ids:
            try:
                eq_code = (
                    await self.session.execute(
                        select(Equivalent.code).where(Equivalent.id == eq_id)
                    )
                ).scalar_one_or_none()
                self.session.add(
                    IntegrityAuditLog(
                        operation_type="PAYMENT",
                        tx_id=tx_id,
                        equivalent_code=str(eq_code or eq_id),
                        state_checksum_before="",
                        state_checksum_after="",
                        # 026 `T2603.1`: the growth this payment's check passed - before, after, limit.
                        affected_participants={
                            "participants": sorted(participant_pids),
                            **(
                                {"debt_growth": growth[eq_id]}
                                if (growth or {}).get(eq_id)
                                else {}
                            ),
                        },
                        invariants_checked={},
                        verification_passed=None,
                        error_details=None,
                    )
                )
            except DBAPIError:
                raise
            except Exception as exc:
                logger.warning(
                    "event=payment.audit_log_failed tx_id=%s error_type=%s",
                    tx_id,
                    type(exc).__name__,
                )

    # ── staged: the caller owns the transaction ──────────────────────────────────────────────────

    async def _settle_staged_failure(
        self, attempt: "_PaymentAttempt", exc: BaseException
    ) -> StagedPaymentResult:
        """What a failed STAGED payment hands back through the caller's savepoint (019 stage 3, `T1905`).

        The caller - the simulator's executor, `real_payments_executor.py` - runs each payment inside a
        savepoint of its own and catches exceptions OUTSIDE it, so anything written before raising is
        rolled back with that savepoint. Hence, by cause:

        * refused before admission - raised, no row (the executor counts a rejection);
        * a transaction-level conflict - raised as `RetryablePaymentConflictException` for the owner's
          whole-phase replay (a deadlock aborts the whole transaction, not a savepoint);
        * an identity collision on `transactions_tx_id_key` - the identity resolver (`_resolve_identity`):
          the winner's stored result, a `409`, or - no winner to read - a retryable conflict;
        * a definitive refusal after admission, transaction usable - the `ABORTED` row is written into
          the caller's transaction and RETURNED as a structured result (`StagedPaymentResult.refusal`),
          so the caller's savepoint keeps it and the tick's commit makes it durable;
        * a definitive refusal that finds the transaction unusable - `PaymentTransactionUnusable`, for
          the owner of the transaction to roll back and record (`T1912`);
        * a cancellation - still propagated; the refusal is written first when the transaction is usable,
          as before stage 3 (whether it survives is the caller's affair).
        """

        if isinstance(exc, asyncio.CancelledError):
            refusal = _definitive_refusal(attempt, exc)
            owner_sink = _ADMITTED_REFUSALS.get()
            if refusal is not None and owner_sink is not None:
                # The owner records it after rolling the phase back (stage-3 review, P2 #3).
                owner_sink.append(refusal)
            elif refusal is not None and not attempt.operation_left_unrolled:
                try:
                    await self._record_refusal_in_transaction(refusal)
                except asyncio.CancelledError:
                    raise
                except (
                    BaseException
                ):  # noqa: BLE001 - logged by the writer; the signal wins
                    pass
            raise exc

        if attempt.identity_collision:
            return await self._resolve_identity(attempt, exc)

        refusal = _definitive_refusal(attempt, exc)
        if refusal is None:
            if isinstance(exc, asyncio.TimeoutError):
                raise TimeoutException("Payment timed out") from exc
            if not isinstance(exc, GeoException):
                classified = _classify_payment_db_error(exc)
                if isinstance(classified, RetryablePaymentConflictException):
                    raise classified from exc
            raise exc
        if attempt.operation_left_unrolled:
            raise PaymentTransactionUnusable(refusal, exc) from exc
        try:
            row = await self._record_refusal_in_transaction(refusal)
        except asyncio.CancelledError:
            raise
        except BaseException as failure:  # noqa: BLE001 - classified below
            classified = (
                failure
                if isinstance(failure, GeoException)
                else _classify_payment_db_error(failure)
            )
            if isinstance(classified, RetryablePaymentConflictException):
                # The database refused the write as a transaction-level conflict: a conflict of the whole
                # transaction, for its owner to replay.
                raise classified from failure
            raise PaymentTransactionUnusable(refusal, failure) from exc
        if row is None:
            # A visible row of this `tx_id` already exists: whoever wrote it, the resolver answers.
            attempt.identity_collision = True
            return await self._resolve_identity(attempt, exc)
        return StagedPaymentResult(
            result=PaymentService._tx_to_payment_result(row),
            post_commit_effects=None,
            refusal=refusal.public_error,
            written_here=True,
        )

    async def _record_refusal_in_transaction(
        self, refusal: DefinitiveRefusal
    ) -> Transaction | None:
        """Write `refusal` as an `ABORTED` row into the CALLER's transaction, in a savepoint of its own.

        The payment operation's savepoint is already rolled back, so this is a new row. Returns it, or
        None when a visible row of the `tx_id` already exists (nothing is overwritten). A failure is
        logged under the event names of the `engine.abort(commit=False)` this replaces
        (`event=payment.<phase>_failed`) and raised: the caller decides what an unrecorded refusal is.
        """

        async def write() -> Transaction | None:
            nested = await self.session.begin_nested()
            try:
                row_id = (
                    await self.session.execute(
                        pg_insert(Transaction)
                        .values(
                            **refusal.row,
                            state="ABORTED",
                            error=refusal.error,
                            signatures=[],
                        )
                        .on_conflict_do_nothing(index_elements=[Transaction.tx_id])
                        .returning(Transaction.id)
                    )
                ).scalar_one_or_none()
            except BaseException:
                if nested.is_active:
                    await nested.rollback()
                raise
            await nested.commit()
            if row_id is None:
                return None
            return (
                await self.session.execute(
                    select(Transaction)
                    .where(Transaction.id == row_id)
                    .execution_options(populate_existing=True)
                )
            ).scalar_one()

        row, failure = await _drain_call(write)
        if failure is not None:
            logger.error(
                "event=payment.%s_failed tx_id=%s error_type=%s",
                refusal.event_prefix,
                refusal.tx_id,
                type(failure).__name__,
            )
            raise failure
        return row

    async def _resolve_identity(
        self, attempt: "_PaymentAttempt", exc: BaseException
    ) -> StagedPaymentResult:
        """The exact identity resolver of the staged path (spec, "Идентичность `tx_id`").

        The caller's own snapshot cannot see a winner that committed after it began, so the winner is
        read on a FRESH transaction of another connection and compared - type, initiator, fingerprint,
        and the run perimeter - by `_resolve_existing_payment`: its stored result, or a `409`. No row
        there (the winner is gone) is answered as a retryable conflict: the owner's next attempt is the
        "one new attempt" the spec allows, on a fresh snapshot.
        """

        def resolve(existing_tx: Transaction | None) -> PaymentResult:
            if existing_tx is None:
                raise RetryablePaymentConflictException() from exc
            return PaymentService._resolve_existing_payment(
                existing_tx,
                sender_id=attempt.sender_id,
                request_fingerprint=str(attempt.fingerprint),
                allowed_participant_pids=attempt.allowed_participant_pids,
            )

        statement = select(Transaction).where(Transaction.tx_id == attempt.tx_id)
        bind = self.session.bind
        if isinstance(bind, AsyncEngine):
            fresh = async_sessionmaker(
                bind=bind, expire_on_commit=False, autoflush=False
            )
            async with fresh() as reader:
                try:
                    result = resolve(
                        (await reader.execute(statement)).scalar_one_or_none()
                    )
                finally:
                    await reader.rollback()
        else:
            # A session bound to one connection (a test's outer transaction) has no other connection
            # to read from; its own snapshot is all there is.
            result = resolve(
                (await self.session.execute(statement)).scalar_one_or_none()
            )
        return StagedPaymentResult(
            result=result,
            post_commit_effects=None,
            refusal=_public_error_of_stored(result),
        )

    # ── pay(): the API wrapper - one transaction per attempt, the owner of its retries ──────────

    @classmethod
    async def pay(
        cls,
        sessions: "Callable[[], Any]",
        sender_id: uuid.UUID,
        request: PaymentCreateRequest,
        *,
        require_signature: bool = True,
        allowed_participant_pids: "AbstractSet[str] | None" = None,
        _service_for: "Callable[[AsyncSession], PaymentService] | None" = None,
    ) -> PaymentResult:
        """Execute a payment as ONE transaction and commit it (019 stage 3).

        Every attempt opens a session from `sessions` (a sessionmaker, or anything whose call returns
        an async context manager yielding a session), runs `execute()` in that session's transaction
        and commits it once. `pay()` owns the retries of the API path: a retryable conflict (40001,
        40P01, the book's `DebtVersionConflict`, a changed owner set) discards the whole attempt and
        the next one starts on a fresh session and snapshot, within `COMMIT_RETRY_ATTEMPTS` attempts
        and the `PAYMENT_TOTAL_TIMEOUT_SECONDS` deadline. A savepoint rollback is never a retry: a
        deadlock or a version conflict belongs to the whole transaction.

        OUTCOMES BY CAUSE (spec, "Окончательный отказ…", the seven-row table; `T1905`):

        * refused BEFORE admission (routing, stop/hold pre-check) - no row; a later submission may run;
        * refused AFTER admission - by this attempt, or by an earlier one of the same request
          (`_Admission`, in-process memory of this call) - a capacity, stop, hold, non-retryable
          internal or terminal-timeout refusal: recorded `ABORTED` with its error, after the attempt's
          rollback is confirmed, in a short transaction of its own; the same identity replays it. A
          concurrent row of the same request found there - `COMMITTED` or `ABORTED` - is answered
          instead of this refusal; a recording that cannot establish the outcome answers the
          retryable `409/E008`, never this refusal (030 `F-030-11`);
        * a transaction-level conflict, including an exhausted retry budget on prepare or commit -
          nothing recorded, `409/E008` with `retryable: true`;
        * an identity collision on `transactions_tx_id_key` - the winner read on a new transaction:
          its stored result or a `409`; no winner - one more attempt within the budget;
        * a COMMIT whose outcome is unknown - neither recorded nor retried: the identity is read, a
          stored row answers, and no row answers with the error (the client's resubmission of the same
          `tx_id` resolves it);
        * a cancellation - propagated; an admitted request whose rollback is confirmed is recorded
          `ABORTED/E007` first; after a confirmed commit it is `COMMITTED` and nothing is recorded.

        Post-commit effects - the SSE event, the route-cache invalidation and the `create`/`commit`
        success metrics - are applied once, after the commit is confirmed, never per attempt and
        never on a stored result's replay.
        """

        _count_payment("create", "start")
        make_service = _service_for or cls
        loop = asyncio.get_running_loop()
        total_timeout_s = float(settings.PAYMENT_TOTAL_TIMEOUT_SECONDS or 10)
        deadline = loop.time() + total_timeout_s
        attempts = max(1, int(settings.COMMIT_RETRY_ATTEMPTS or 1))
        attempt_no = 0
        admission: _Admission | None = None
        reroutes_left, fresh_graph = (
            1,
            False,
        )  # 027 stage 1: ONE re-route per request, not per attempt
        owns_sessions = (
            _service_for is None
        )  # a borrowed session's transaction is its caller's: never rolled back
        while True:
            attempt_no += 1
            outcome = None
            try:
                async with sessions() as session:
                    service = make_service(session)
                    outcome = await service._pay_attempt(
                        sessions,
                        sender_id,
                        request,
                        require_signature=require_signature,
                        allowed_participant_pids=allowed_participant_pids,
                        deadline=deadline,
                        attempt_no=attempt_no,
                        attempts=attempts,
                        admission=admission,
                        fresh_graph=fresh_graph,
                        may_reroute=reroutes_left > 0,
                        release_before_routing=owns_sessions,
                    )
                if isinstance(outcome, _RetryAttempt):
                    admission = outcome.admission or admission
                    fresh_graph = outcome.reroute
                    if (
                        outcome.reroute
                    ):  # not a conflict retry: it spends no attempt of the conflict budget
                        reroutes_left -= 1
                        attempt_no -= 1
                    await asyncio.sleep(outcome.delay_seconds)
                    continue
            except asyncio.CancelledError as cancelled:
                # 035 A11. A cancellation INSIDE an attempt is settled by the attempt and arrives here with
                # `outcome` unset: nothing more to do. One that arrives AFTER the attempt returned a retry - at the
                # close of its session, or in the wait above - has no attempt to settle it; the loop itself and the
                # retry decision are as they were.
                if isinstance(outcome, _RetryAttempt):
                    await service._record_cancelled_between_attempts(
                        sessions,
                        outcome.admission or admission,
                        allowed_participant_pids,
                        cancelled,
                        deadline,
                    )
                raise
            return outcome

    @staticmethod
    def _state_after(
        admission: "_Admission | None",
        allowed_participant_pids: "AbstractSet[str] | None",
    ) -> "_PaymentAttempt":
        """A fresh attempt state: empty, or - when an earlier attempt of the request was ADMITTED - carrying that
        admission's identity and the current perimeter (`admitted` stays False, `row` None; `_Admission.covers`
        then holds for it). The identity comes from `pay()`'s own `_Admission`, never from the raw request.
        """

        if admission is None:
            return _PaymentAttempt()
        return _PaymentAttempt(
            tx_id=admission.tx_id,
            fingerprint=admission.fingerprint,
            sender_id=admission.sender_id,
            allowed_participant_pids=allowed_participant_pids,
        )

    async def _record_cancelled_between_attempts(
        self,
        sessions,
        admission: "_Admission | None",
        allowed_participant_pids: "AbstractSet[str] | None",
        cancelled: asyncio.CancelledError,
        deadline: float,
    ) -> None:
        """A cancellation that reached `pay()` BETWEEN two attempts - while the failed attempt's session was being
        closed, or during the wait before the next one (035 A11).

        No attempt is running, so no attempt settles it. When an earlier attempt was admitted, it is the refusal
        every other window records: `ABORTED/E007` "Payment cancelled", through `_record_refusal` - the winner is
        resolved, the wait for a connection is bounded, and a recording that cannot establish the outcome leaves
        the cancellation as the answer. The rollback it requires is confirmed: the attempt that returned the retry
        ended its transaction (`_end_failed_attempt`) before returning. Without an admission nothing is recorded.
        """

        if admission is None:
            return
        refusal = _definitive_refusal(
            self._state_after(admission, allowed_participant_pids), cancelled, admission
        )
        if refusal is not None:
            await self._record_refusal(
                sessions, refusal, cancelled=cancelled, deadline=deadline
            )

    async def _pay_attempt(
        self,
        sessions,
        sender_id: uuid.UUID,
        request: PaymentCreateRequest,
        *,
        require_signature: bool,
        allowed_participant_pids: "AbstractSet[str] | None",
        deadline: float,
        attempt_no: int,
        attempts: int,
        admission: "_Admission | None" = None,
        fresh_graph: bool = False,
        may_reroute: bool = False,
        release_before_routing: bool = False,
    ) -> "PaymentResult | _RetryAttempt":
        # 035 A10. THE ATTEMPT'S STATE IS FRESH BEFORE ANYTHING OF THE ATTEMPT CAN FAIL. `execute()` resets it too,
        # but the connection is now taken before `execute()`, and a service that runs several payments
        # (`create_payment`, `create_payment_internal`: `_service_for` hands out `self`) would otherwise settle a
        # failed checkout against the PREVIOUS payment's state.
        # When an earlier attempt of THIS request was admitted (`admission`, `pay()`'s own memory - never derived
        # from the raw request), the state carries that identity and the current perimeter, so that a failure
        # before `execute()` establishes them is settled as what it is: a refusal after admission
        # (`_Admission.covers`, unchanged, then holds). Not admitted here: `admitted` stays False and `row` None.
        # AFTER ADMISSION THAT IS ANY NON-RETRYABLE FAILURE OF THE CHECKOUT, not only a timeout: a one-off
        # infrastructure failure of it is recorded `ABORTED/E010` like every non-retryable internal failure after
        # admission (spec 019), and the signed identity is spent - the same request again is answered `ABORTED`.
        # 035 A11: `execute()` is handed THIS state (`attempt_state`) instead of replacing it with an empty one, so
        # the identity also covers `execute()`'s reads before it establishes the identity itself. A cancellation
        # there, after an earlier admission, was settled as "never admitted": no row, and the same signed request
        # ran when sent again (spec 019 requires `ABORTED/E007` and forbids the later execution).
        self._attempt = self._state_after(admission, allowed_participant_pids)
        try:
            # Fix-delta of the §15 review of `c27a2fbe` (Н2): what the request is refused for WITHOUT SQL is checked
            # before the connection is taken - `execute()` checks it again as its first act, from the same
            # definition. An invalid request checks nothing out and is answered its own 400 on an exhausted pool.
            self._checked_without_sql(request)
            await self._connect_within(deadline)
            staged = await self.execute(
                sender_id,
                request,
                require_signature=require_signature,
                allowed_participant_pids=allowed_participant_pids,
                deadline=deadline,
                # 027 stage 1: every attempt routes on the shared cache - a conflict retry does not rebuild
                # the graph - except the request's one re-route, which builds it afresh.
                use_shared_routing_cache=not fresh_graph,
                release_before_routing=release_before_routing,
                record_refusal=False,
                emit_start=False,
                attempt_state=self._attempt,
            )
        except BaseException as exc:
            return await self._settle_failed_attempt(
                sessions,
                exc,
                where="execute",
                deadline=deadline,
                attempt_no=attempt_no,
                attempts=attempts,
                admission=admission,
                may_reroute=may_reroute,
            )

        # THE ONE COMMIT of the payment.
        try:
            async with asyncio.timeout_at(deadline):
                await self.session.commit()
        except BaseException as exc:
            return await self._settle_failed_commit(
                sessions,
                exc,
                deadline=deadline,
                attempt_no=attempt_no,
                attempts=attempts,
                effects=staged.post_commit_effects,
            )

        if staged.post_commit_effects is not None:
            staged.post_commit_effects.apply_once()
        return staged.result

    async def _connect_within(self, deadline: float) -> None:
        """Take the attempt's connection, waiting for the pool no longer than the payment's deadline (035 A10).

        Until here the first checkout happened inside `execute()`'s first statement, BEFORE the deadline was
        entered: with the pool exhausted a payment waited `DB_POOL_TIMEOUT_SECONDS` (30 s against a 10 s budget,
        measured) and then left as a raw `sqlalchemy.exc.TimeoutError`, answered 500/E010. Either timeout - the
        deadline's or the pool's own - is now the declared refusal by time (504/E007), raised to the owner of the
        attempt, which settles it like any failure of `execute()`.

        No statement is sent: `connection()` begins the session's transaction and checks a connection out, so
        `SHOW transaction_isolation` is still the first statement of the payment. A session that already holds
        its connection returns at once. The wait is this coroutine's own - not shielded, not moved to a task - so
        a cancellation of the caller ends it and nothing is left checked out.

        WHAT THIS DOES NOT BOUND: a statement already running on the connection. The reads `execute()` makes
        before it enters its deadline, and any statement after, are limited by nothing here (the engine sets no
        `statement_timeout` or `command_timeout`). `pay()` has no complete wall-clock bound.
        Nor the two OTHER checkouts `pay()` makes while settling (found by the review of `c27a2fbe`, recorded in
        `specs/BACKLOG.md`, not changed): the read of the winner after a `tx_id` collision
        (`_settle_failed_attempt` -> `_read_existing`) waits for the pool outside the deadline and lets the pool's
        raw `TimeoutError` out; the read after a COMMIT of unknown outcome (`_settle_failed_commit` ->
        `_read_existing_row` under `_drain_call`) waits for the pool with no bound of its own and is not ended by
        a cancellation.
        """

        try:
            async with asyncio.timeout_at(deadline):
                await self.session.connection()
        except (asyncio.TimeoutError, PoolTimeoutError) as exc:
            raise TimeoutException("Payment timed out") from exc

    def _retry_or_none(
        self,
        exc: BaseException,
        *,
        where: str,
        deadline: float,
        attempt_no: int,
        attempts: int,
        admission: "_Admission | None" = None,
    ) -> "_RetryAttempt | None":
        """Another attempt, if the budget has one; the attempt's rollback is the caller's to do first."""

        if attempt_no >= attempts:
            return None
        base_seconds = max(0.0, settings.COMMIT_RETRY_BASE_DELAY_MS / 1000.0)
        cap_seconds = max(base_seconds, settings.COMMIT_RETRY_MAX_DELAY_MS / 1000.0)
        delay = min(cap_seconds, base_seconds * (2 ** (attempt_no - 1)))
        delay *= 1.0 + 0.25 * random.random()
        if asyncio.get_running_loop().time() + delay >= deadline:
            return None
        logger.warning(
            "event=payment.attempt_retry attempt=%s/%s delay_s=%.3f pgcode=%s where=%s",
            attempt_no,
            attempts,
            delay,
            _conflict_cause(exc),
            where,
        )
        return _RetryAttempt(delay, admission)

    async def _rollback_attempt(self) -> None:
        """Roll the attempt's transaction back, to completion even under cancellation."""

        failure = await _drain_payment_cleanup(self.session.rollback)
        if failure is not None and not isinstance(failure, asyncio.CancelledError):
            logger.error(
                "event=payment.attempt_rollback_failed tx_id=%s error_type=%s",
                str(getattr(self._attempt, "tx_id", None)),
                type(failure).__name__,
            )
            raise GeoException() from failure

    async def _end_failed_attempt(self) -> None:
        """End the transaction of an attempt whose `execute()` failed; the next one starts fresh.

        Nothing of the payment is in it: `execute()` rolled its operation savepoint back (or invalidated
        the connection when it could not), and before the operation it only reads. So the transaction is
        COMMITTED when it can be - that keeps a borrowed session's objects loaded (`expire_on_commit` is
        off; a rollback would expire them) and keeps whatever its caller had staged - and rolled back
        when it cannot (an aborted or invalidated transaction). Either way the next statement opens a
        new snapshot.

        RETURNING NORMALLY IS THE CONFIRMATION that the attempt's effects cannot land: its operation was
        rolled back (or its connection invalidated) and its transaction has ended without them. When
        even the rollback fails this raises, and nothing is recorded for the attempt (spec: a refusal is
        recorded only after a confirmed rollback).
        """

        if getattr(getattr(self, "_attempt", None), "operation_left_unrolled", False):
            # The operation's savepoint could not be rolled back: never commit this transaction.
            await self._rollback_attempt()
            return
        failure = await _drain_payment_cleanup(self.session.commit)
        if failure is None or isinstance(failure, asyncio.CancelledError):
            return
        await self._rollback_attempt()

    async def _settle_failed_attempt(
        self,
        sessions,
        exc: BaseException,
        *,
        where: str,
        deadline: float,
        attempt_no: int,
        attempts: int,
        admission: "_Admission | None" = None,
        may_reroute: bool = False,
    ) -> "PaymentResult | _RetryAttempt":
        attempt: _PaymentAttempt = getattr(self, "_attempt", None) or _PaymentAttempt()
        await self._end_failed_attempt()
        admission = _Admission.of(attempt) or admission

        if isinstance(exc, asyncio.CancelledError):
            refusal = _definitive_refusal(attempt, exc, admission)
            if refusal is not None:
                await self._record_refusal(
                    sessions, refusal, cancelled=exc, deadline=deadline
                )
            raise exc

        if attempt.identity_collision:
            # THE EXACT IDENTITY RESOLVER (spec, "Идентичность `tx_id`"): the winner is read on a new
            # transaction and compared - type, initiator, fingerprint; its stored result or a 409.
            existing = await self._read_existing(sessions, str(attempt.tx_id))
            if existing is not None:
                return existing
            # No winner to read (it rolled back): one more attempt within the budget.
            retry = self._retry_or_none(
                exc,
                where="identity",
                deadline=deadline,
                attempt_no=attempt_no,
                attempts=attempts,
                admission=admission,
            )
            if retry is not None:
                return retry
            raise RetryablePaymentConflictException() from exc

        public_error = (
            exc if isinstance(exc, GeoException) else _classify_payment_db_error(exc)
        )
        if isinstance(public_error, RetryablePaymentConflictException):
            retry = self._retry_or_none(
                exc,
                where=where,
                deadline=deadline,
                attempt_no=attempt_no,
                attempts=attempts,
                admission=admission,
            )
            if retry is not None:
                return retry
            # EXHAUSTED: still a conflict, never a definitive refusal - nothing is recorded, and the
            # client's resubmission of the same tx_id executes (`FORK-4`).
            if exc is public_error:
                raise exc
            raise public_error from exc

        if (
            attempt.reroutable
            and may_reroute
            and asyncio.get_running_loop().time() < deadline
        ):
            # 027 stage 1 (GEO's `buildPathsAgain`): the capacity refusal came from a graph that may be stale.
            # Nothing is recorded yet - the refusal is final only after the one re-route, in a fresh
            # transaction within the same deadline (019's "final after admission" now holds after it).
            logger.info("event=payment.reroute tx_id=%s", attempt.tx_id)
            return _RetryAttempt(0.0, admission, reroute=True)
        refusal = _definitive_refusal(attempt, exc, admission)
        if refusal is not None:
            stored = await self._record_refusal(sessions, refusal, deadline=deadline)
            if stored is not None:
                return stored
        raise exc

    async def _settle_failed_commit(
        self,
        sessions,
        exc: BaseException,
        *,
        deadline: float,
        attempt_no: int,
        attempts: int,
        effects: "PaymentPostCommitEffects | None" = None,
    ) -> "PaymentResult | _RetryAttempt":
        attempt: _PaymentAttempt = self._attempt
        sqlstate = _payment_db_sqlstate(exc) if isinstance(exc, DBAPIError) else None
        await self._rollback_attempt()

        if commit_refused_by_server(sqlstate):
            # The server ANSWERED the COMMIT with an error: it rolled the transaction back, nothing
            # landed - the rollback is confirmed.
            if sqlstate in _RETRYABLE_PAYMENT_SQLSTATES:
                retry = self._retry_or_none(
                    exc,
                    where="commit",
                    deadline=deadline,
                    attempt_no=attempt_no,
                    attempts=attempts,
                    admission=_Admission.of(attempt),
                )
                if retry is not None:
                    return retry
                # Exhausted on the commit: a conflict, never recorded (`FORK-4`).
                raise RetryablePaymentConflictException() from exc
            refusal = _definitive_refusal(attempt, exc)
            if refusal is not None:
                stored = await self._record_refusal(
                    sessions, refusal, deadline=deadline
                )
                if stored is not None:
                    return stored
            raise _classify_payment_db_error(exc) from exc

        # Any other failure of the COMMIT - a timeout, a lost connection, a cancellation - leaves its
        # outcome UNKNOWN: the commit may have landed, and a successful rollback afterwards does not
        # refute it. The identity is read; a stored row answers. No row does NOT prove the rollback (a
        # commit in flight may still land), so nothing is terminalized and nothing is retried: the
        # caller gets the error, and a resubmission of the same tx_id reads whichever outcome it was.
        read, read_error = await _drain_call(
            lambda: self._read_existing_row(sessions, str(attempt.tx_id))
        )
        existing, row_id = read if read is not None else (None, None)
        if read_error is not None:
            logger.error(
                "event=payment.%s tx_id=%s error_type=%s",
                (
                    "timeout_recovery_read_failed"
                    if isinstance(exc, asyncio.TimeoutError)
                    else "commit_recovery_read_failed"
                ),
                str(attempt.tx_id),
                type(read_error).__name__,
            )
            if isinstance(exc, asyncio.CancelledError):
                raise exc
            if (
                isinstance(read_error, GeoException)
                and 400 <= read_error.status_code < 500
            ):
                raise read_error
            raise GeoException() from read_error
        if (
            existing is not None
            and existing.status == "COMMITTED"
            and effects is not None
            and attempt.row is not None
            and row_id == attempt.row.get("id")
        ):
            # THIS attempt's commit landed (the row is its own, by row id): its post-commit effects
            # belong to it, and nothing else will ever apply them - applied once here (019 stage-3
            # review, P2 #4). A stored row of another, older commit is answered without effects.
            effects.apply_once()
        if isinstance(exc, asyncio.CancelledError):
            raise exc
        if existing is not None:
            return existing
        logger.warning(
            "event=payment.commit_outcome_unresolved tx_id=%s error_type=%s",
            str(attempt.tx_id),
            type(exc).__name__,
        )
        if isinstance(exc, asyncio.TimeoutError):
            raise TimeoutException("Payment timed out") from exc
        raise GeoException() from exc

    async def _read_existing(self, sessions, tx_id: str) -> PaymentResult | None:
        """The stored row of `tx_id` on a NEW transaction, through the idempotency policy."""

        result, _row_id = await self._read_existing_row(sessions, tx_id)
        return result

    async def _read_existing_row(
        self, sessions, tx_id: str
    ) -> "tuple[PaymentResult | None, uuid.UUID | None]":
        """`_read_existing`, and the row's id - which tells THIS attempt's row from an older one."""

        attempt: _PaymentAttempt = self._attempt
        async with sessions() as session:
            try:
                existing_tx = (
                    await session.execute(
                        select(Transaction)
                        .where(Transaction.tx_id == tx_id)
                        .execution_options(populate_existing=True)
                    )
                ).scalar_one_or_none()
                if existing_tx is None:
                    return None, None
                row_id = existing_tx.id
                return (
                    self._resolve_existing_payment(
                        existing_tx,
                        sender_id=attempt.sender_id,
                        request_fingerprint=str(attempt.fingerprint),
                        allowed_participant_pids=attempt.allowed_participant_pids,
                    ),
                    row_id,
                )
            finally:
                await session.rollback()

    async def _record_refusal(
        self,
        sessions,
        refusal: DefinitiveRefusal,
        *,
        cancelled: asyncio.CancelledError | None = None,
        deadline: float | None = None,
    ) -> PaymentResult | None:
        """`record_definitive_refusal`, run to its end even under the caller's cancellation.

        A recording that fails is logged (`event=payment.<phase>_abort_failed`, the names the code
        before stage 3 used for its `engine.abort`) and answered with a safe 500 - the original error
        is not answered after a refusal that could not be recorded - except under a cancellation,
        which stays the caller's signal (`cancelled`). A cancellation that arrives while recording is
        re-raised once the recording has finished. A recording that could not establish the outcome
        (`RefusalNotRecorded`) answers the retryable `409/E008` - "send the same request again" - and
        a winner in either terminal state is returned as the stored result (030 `F-030-11`).
        """

        # 035 A10: `pay()` bounds the recording's wait for a connection too (the pool may still be exhausted - that
        # can be why the attempt was refused). A wait that gives up is `RefusalNotRecorded` below, never a refusal
        # reported as stored.
        stored, failure = await _drain_call(
            lambda: record_definitive_refusal(
                sessions, refusal, deadline=deadline, bound_connection_wait=True
            )
        )
        if failure is None:
            return stored
        if isinstance(failure, asyncio.CancelledError):
            raise failure
        if isinstance(failure, RefusalNotRecorded):
            cause = (
                _payment_db_sqlstate(failure.__cause__)
                if failure.__cause__ is not None
                else None
            )
            logger.warning(
                "event=payment.refusal_not_recorded tx_id=%s pgcode=%s",
                refusal.tx_id,
                cause,
            )
            if cancelled is not None:
                raise cancelled
            # 030 `F-030-11`: the outcome is NOT established - not this request's refusal (another transaction
            # of the same `tx_id` may still commit). The existing answer for that: retryable, send it again.
            raise RetryablePaymentConflictException() from failure
        logger.error(
            "event=payment.%s_failed tx_id=%s error_type=%s",
            refusal.event_prefix.replace("_nested", ""),
            refusal.tx_id,
            type(failure).__name__,
        )
        if cancelled is not None:
            raise cancelled
        if isinstance(failure, GeoException) and 400 <= failure.status_code < 500:
            # The identity check on the row that won: another request owns this tx_id.
            raise failure
        raise GeoException() from failure

    # THE READ SIDE lives in `app/core/payments/read.py` since 2026-10-09 (035 A8, F-035-5); the three names below
    # stay on the class and delegate, with the signatures they had.

    async def get_payment_for_participant(
        self,
        tx_id: str,
        *,
        requester_participant_id: uuid.UUID,
        requester_pid: str,
    ) -> PaymentResult:
        return await payment_read.get_payment_for_participant(
            self.session,
            tx_id,
            requester_participant_id=requester_participant_id,
            requester_pid=requester_pid,
        )

    #: A stored row as a `PaymentResult`. Also what the idempotent replay answers with
    #: (`_resolve_existing_payment`, `_settle_staged_failure`), under this name, unchanged.
    _tx_to_payment_result = staticmethod(payment_read.tx_to_payment_result)

    async def list_payments(
        self,
        *,
        requester_participant_id: uuid.UUID,
        requester_pid: str,
        direction: Literal["sent", "received", "all"] = "all",
        equivalent: str | None = None,
        status: Literal["COMMITTED", "ABORTED", "all"] = "all",
        from_date: datetime | None = None,
        to_date: datetime | None = None,
        page: int = 1,
        per_page: int = 20,
    ) -> List[PaymentResult]:
        return await payment_read.list_payments(
            self.session,
            requester_participant_id=requester_participant_id,
            requester_pid=requester_pid,
            direction=direction,
            equivalent=equivalent,
            status=status,
            from_date=from_date,
            to_date=to_date,
            page=page,
            per_page=per_page,
        )


async def record_definitive_refusal(
    sessions,
    refusal: DefinitiveRefusal,
    *,
    deadline: float | None = None,
    bound_connection_wait: bool = False,
) -> PaymentResult | None:
    """Record `refusal` as an `ABORTED` row in a SHORT TRANSACTION OF ITS OWN (019 stage 3, `T1905`).

    Called only after the refused attempt's own transaction is confirmed rolled back: by `pay()` for
    the API, and by the simulator's money-phase owner for a staged payment that left the tick's
    transaction unusable (`T1912`). `sessions` is a session factory whose call returns an async context
    manager yielding a session.

    RESOLVES A CONCURRENT WINNER, NEVER OVERWRITES. The insert yields to a row of the same `tx_id` that
    already exists (`ON CONFLICT DO NOTHING`); that row is then read and its identity checked - type,
    initiator, fingerprint (`_resolve_existing_payment`, a `409` for another request). The winner of the
    same request is returned IN EITHER TERMINAL STATE (030 `F-030-11`, owner rule 028 В-6): a `COMMITTED`
    one always wins, as it did in `engine.abort`, and an `ABORTED` one - another attempt's refusal - is the
    outcome every replay answers, so this request answers it too instead of its own error. Returns None
    only when THIS refusal was recorded. An outcome it cannot establish - the bounded lock wait gave up,
    or the transient retries ran out - is `RefusalNotRecorded`, never a recorded refusal.

    `bound_connection_wait` (035 A10; `pay()` sets it, the default is the behaviour before it): the wait for
    this short transaction's CONNECTION is bounded by the same budget as its lock wait - the rest of the
    deadline, at least the grace - and a wait that gives up, by that budget or by the pool's own timeout, is
    `RefusalNotRecorded` as well. Without it the first statement waits for the pool as long as
    `DB_POOL_TIMEOUT_SECONDS` and a pool timeout leaves as `sqlalchemy.exc.TimeoutError`; that is still the
    simulator's money-phase owner's path, which this argument deliberately does not change.
    """

    values = dict(refusal.row)
    values.update(state="ABORTED", error=refusal.error, signatures=[])
    tries = max(1, int(settings.COMMIT_RETRY_ATTEMPTS or 1))
    last_error: BaseException | None = None
    for _ in range(tries):
        # BOUNDED (stage-3 review, P2 #5): the rest of the deadline, at least the grace.
        if deadline is not None:
            remaining_ms = int((deadline - asyncio.get_running_loop().time()) * 1000)
        else:
            remaining_ms = int(float(settings.COMMIT_TIMEOUT_SECONDS or 5) * 1000)
        lock_timeout_ms = max(_REFUSAL_RECORD_LOCK_GRACE_MS, remaining_ms)
        async with sessions() as session:
            try:
                if bound_connection_wait:
                    try:
                        async with asyncio.timeout(lock_timeout_ms / 1000):
                            await session.connection()
                    except (asyncio.TimeoutError, PoolTimeoutError) as exc:
                        raise RefusalNotRecorded(refusal.tx_id) from exc
                await session.execute(
                    text(f"SET LOCAL lock_timeout = '{int(lock_timeout_ms)}ms'")
                )
                inserted = (
                    await session.execute(
                        pg_insert(Transaction)
                        .values(**values)
                        .on_conflict_do_nothing(index_elements=[Transaction.tx_id])
                        .returning(Transaction.id)
                    )
                ).scalar_one_or_none()
                existing = None
                if inserted is None:
                    existing = (
                        await session.execute(
                            select(Transaction)
                            .where(Transaction.tx_id == refusal.tx_id)
                            .execution_options(populate_existing=True)
                        )
                    ).scalar_one_or_none()
                await session.commit()
            except DBAPIError as exc:
                await session.rollback()
                if _payment_db_sqlstate(exc) == "55P03":
                    raise RefusalNotRecorded(refusal.tx_id) from exc
                if _payment_db_sqlstate(exc) in _RETRYABLE_PAYMENT_SQLSTATES:
                    last_error = exc  # rolled back by the server: the whole short transaction again
                    continue
                raise
            except BaseException:
                await session.rollback()
                raise
        if inserted is not None:
            _count_payment("abort", "success")
            return None
        if existing is None:
            # Yielded to a row that is gone again: nothing to resolve against, try the insert again.
            continue
        resolved = PaymentService._resolve_existing_payment(
            existing,
            sender_id=refusal.sender_id,
            request_fingerprint=refusal.fingerprint,
            allowed_participant_pids=refusal.allowed_participant_pids,
        )
        return resolved
    # Out of tries on transient conflicts, or the row yielded to vanished each time: nothing established.
    raise RefusalNotRecorded(refusal.tx_id) from last_error


def _probe_062():
    from app.schemas.simulator import SimulatorActionError

    return SimulatorActionError
