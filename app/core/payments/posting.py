"""Posting a payment into the book: the one path by which declared routes become debts (064 F1).

Two public functions, both inside the CALLER'S transaction, neither ends it:

* `bind_routes` - the binding phase: checks the routes against the request, locks their participants and lines,
  checks status, step, capacity and policy, and returns the declaration (the immutable intent);
* `apply_declaration` - the money of a declaration: pre-state, envelope, flows through `Book`, checks, audit row.

What the caller owes them is in their docstrings; the calls and their order around one payment are in
`PaymentService._run_payment_operation`. This module knows no client signature, route search, attempt or HTTP, and
does not import `payments/service.py`, `payments/router.py`, `app.api` or the simulator
(`tests/unit/test_p064_posting_boundaries.py`, which also keeps the list of callers of `apply_declaration`).
"""

import logging
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ledger.book import Book, PaymentFlow, operation_for
from app.core.money_boundary import MoneyBoundary
from app.core.payments.capacity import (
    pair_capacity,
    pair_rules,
    pending_pair_capacity,
    route_breaks_policy,
)
from app.db.models.audit_log import IntegrityAuditLog
from app.db.models.debt import Debt
from app.db.models.equivalent import Equivalent
from app.db.models.participant import Participant
from app.utils.exceptions import GeoException, RoutingException
from app.utils.money import to_money_str
from app.utils.validation import money_step, require_money_step

logger = logging.getLogger(__name__)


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

    Immutable, and built ONLY from the routes the binding phase validated (`bind_routes`) - never from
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


async def bind_routes(
    session: AsyncSession,
    *,
    tx_id: str,
    routes: "list[tuple[list[str], Decimal]]",
    equivalent_id: uuid.UUID,
    payer: str,
    payee: str,
    amount: Decimal,
) -> PaymentDeclaration:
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

    WHAT IT DOES NOT DO (064): it finds no route, does not read the operator stop or the integrity hold, writes
    nothing and ends no transaction. The caller's transaction is READ COMMITTED, checked by its first query
    (`MoneyBoundary.require_read_committed`). The locks it takes live as long as that transaction: a declaration
    applied in ANOTHER one needs them taken again there (see `apply_declaration`).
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
            await session.execute(
                select(Participant.id, Participant.pid).where(Participant.pid.in_(pids))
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
    await MoneyBoundary(session).refuse_suspended_participants(participants.values())
    locked = await MoneyBoundary(session).lock_pair_lines(
        {
            (equivalent_id, participants[u], participants[v])
            for path, _ in routes
            for u, v in zip(path, path[1:])
        }
    )
    # 028 `F-028-23` (owner В-4): no declared flow finer than the equivalent's step - whatever route the router
    # handed over (a forced or stale split included). See `_step` for why a plain read is enough.
    code, precision = await _step(session, equivalent_id)
    for _path, route_amount in routes:
        require_money_step(Decimal(route_amount), precision=precision, equivalent=code)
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
            available, lines = await _segment(
                session, sender_id, receiver_id, equivalent_id, step, locked=locked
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
    session: AsyncSession,
    *,
    sender_id: uuid.UUID,
    receiver_id: uuid.UUID,
    equivalent_id: uuid.UUID,
) -> Decimal:
    """The available capacity of one flow edge, read on the committed state behind the pair's line locks."""

    return (await _segment(session, sender_id, receiver_id, equivalent_id))[0]


async def _segment(
    session: AsyncSession,
    sender_id,
    receiver_id,
    equivalent_id,
    step=None,
    *,
    locked: "list | None" = None,
) -> "tuple[Decimal, list]":
    """Capacity of one hop and its pair's active lines `(owner_id, limit, policy, ...)`: the core's FINAL check.

    Read AFTER `bind_routes` locked every non-closed line of the pair `FOR UPDATE` (027 stage 2; until then
    `FOR SHARE` here, 024 `T2415.3`, and SERIALIZABLE): a line change committed before the lock is read, a
    later one waits for this payment - which may also close a line (`Book`'s completion UPDATEs a requested
    one). A pair holding a requested close (026 `T2603.1`, В2) carries only what shrinks its debt
    (`pending_pair_capacity`). Not the router's nor `/balance`'s. Order: pair lines -> equivalent row
    `FOR SHARE` -> debts."""

    pair = {sender_id, receiver_id}
    # ONLY the rows this payment locked (027 stage 2, §15 P1): a line created after the lock does not exist here.
    if locked is None:  # a direct call outside the binding phase locks the pair itself
        locked = await MoneyBoundary(session).lock_pair_lines(
            [(equivalent_id, sender_id, receiver_id)]
        )
    step = (
        step
        if step is not None
        else money_step((await _step(session, equivalent_id))[1])
    )
    lines = [
        row
        for row in locked
        if row.equivalent_id == equivalent_id
        and row.status == "active"
        and {row.from_participant_id, row.to_participant_id} == pair
    ]
    rows = lines  # 028 `F-028-29`: a requested close leaves its line `active`, limit 0 (no `frozen` any more)
    receiver_owes = await _debt_amount(session, receiver_id, sender_id, equivalent_id)
    sender_owes = await _debt_amount(session, sender_id, receiver_id, equivalent_id)
    limit = next((limit for owner, limit, *_ in lines if owner == receiver_id), None)
    capacity = pair_capacity(
        line_limit=limit,
        payer_owes=sender_owes,
        payee_owes=receiver_owes,
        pair_has_active_line=bool(lines),
    )
    if any(row.close_requested_at is not None for row in rows):
        capacity = pending_pair_capacity(capacity, payee_owes=receiver_owes, step=step)
    return capacity, list(lines)


async def _step(session: AsyncSession, equivalent_id: uuid.UUID) -> tuple[str, int]:
    """`(code, precision)` of the equivalent (028 `F-028-23`). A plain read, NOT the stop's row lock (which the
    money phase takes, T1544 - taking it here made a stop arriving after the binding wait for the payment): a
    payment crosses lines of the equivalent, and the admin refuses to lower the precision of an equivalent that
    has any line (`F-028-25`), so the step read here can only have become finer - and an amount or a bound in
    the coarser step is a multiple of the finer one."""

    row = (
        await session.execute(
            select(Equivalent.code, Equivalent.precision).where(
                Equivalent.id == equivalent_id
            )
        )
    ).one_or_none()
    return (str(row[0]), int(row[1])) if row is not None else ("?", 8)


async def _debt_amount(
    session: AsyncSession,
    debtor_id: uuid.UUID,
    creditor_id: uuid.UUID,
    equivalent_id: uuid.UUID,
) -> Decimal:
    value = (
        await session.execute(
            select(Debt.amount).where(
                Debt.debtor_id == debtor_id,
                Debt.creditor_id == creditor_id,
                Debt.equivalent_id == equivalent_id,
            )
        )
    ).scalar_one_or_none()
    return value if value is not None else Decimal("0")


async def apply_declaration(
    session: AsyncSession, declaration: PaymentDeclaration, *, payload: dict
) -> None:
    """The money: pre-state, the envelope BEFORE the first debt write, the flows, the checks.

    THE CALLER'S DUTIES (064), all in THIS transaction, before the call. Nothing here checks them:

    1. READ COMMITTED, checked by the transaction's first query (`MoneyBoundary.require_read_committed`).
    2. The locks of the declaration's participants and of the lines of all its pairs. `bind_routes` takes
       them; a transaction other than the one that bound the routes takes them itself, in this order
       (`MoneyBoundary.lock_participants`, then `lock_pair_lines`).
    3. After the lines and before the debts, the `FOR SHARE` lock of every equivalent row of the declaration.
       `MoneyBoundary.refuse_inactive_equivalents` takes it, and it alone orders this money against the operator
       stop and the integrity hold. What to answer a stopped equivalent is the caller's decision; the
       lock itself is not optional.
    4. The `Transaction` row of `tx_id` is already inserted and flushed.

    And after it: when this raises, the caller rolls back its transaction, or its own savepoint around BOTH the
    `Transaction` row and this call. The operation savepoint below opens after that row and cannot undo it.
    `payload` is the payment's: the audit row takes its participants from `from`, `to` and `routes[*].path`.

    It does not decide on the stop, inserts no `Transaction` and ends no transaction.

    THE ENVELOPE AND ITS INTENT (`FORK-8`). `Book.operation` INSERTs and flushes the envelope at open,
    so it is on this connection before `Book` writes the first debt: a payment's statement of what it
    is about to do exists before it does any of it. The intent is the DECLARATION - built by
    `bind_routes` from the validated routes, never from applied effects, journal entries or final
    debts - plus the pre-state read here. An intent read back from the result could not disagree
    with it, and being able to disagree is the entire reason it is recorded (criterion (b)).

    THE CHECKS (`FORK-9`), after the writes and a flush, inside the operation's rollback boundary:
    `check_payment_delta` against the declared flows, `check_debt_growth` and `check_debt_symmetry`
    over the affected pairs (`Book.post` replaces none of them). Their refusal raises and the
    operation savepoint rolls back everything written here. Then the integrity audit row per equivalent,
    TRANSACTIONALLY: a database error writing it propagates; any other failure of the audit is best-effort.
    """

    tx_id = declaration.tx_id
    equivalent_ids = declaration.equivalent_ids()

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
            eq_id: await MoneyBoundary(session)._snapshot_net_positions(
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
            await MoneyBoundary(session).check_payment_delta(
                equivalent_id=eq_id,
                flows=flows_by_equivalent.get(eq_id, []),
                net_positions_before=net_positions_before.get(eq_id, {}),
                pairs=pairs,
            )

        await _write_integrity_audit(
            session,
            tx_id,
            payload=payload,
            equivalent_ids=list(pairs_by_equivalent),
            growth=growth,
        )


async def _write_integrity_audit(
    session: AsyncSession,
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
                await session.execute(
                    select(Equivalent.code).where(Equivalent.id == eq_id)
                )
            ).scalar_one_or_none()
            session.add(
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
