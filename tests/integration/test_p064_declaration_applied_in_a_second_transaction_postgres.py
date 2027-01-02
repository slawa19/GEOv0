"""064 `T6402` (F1): a declaration bound in one transaction is applied in ANOTHER one, by the public entry.

The use `app/core/payments/posting.py` exists for: transaction 1 calls `bind_routes` and commits no money; transaction
2 meets the caller's duties of `apply_declaration` by itself (READ COMMITTED, participants and lines, the `FOR SHARE`
of the equivalent, the `Transaction` row) and applies the declaration. Route A -> B -> C, one intermediate node.

* the debts are the declared ones, and the book reconciles (`verify_journal_equals_change`, baseline taken before);
* a rollback of transaction 2 leaves no debt, envelope, journal entry, audit row or `Transaction`;
* an operator stop arriving after the money WAITS for transaction 2 - observed as a lock wait on its backend
  (`pg_blocking_pids`), not by time. CONTROL: the same schedule without duty 3 (the equivalent's `FOR SHARE`): the stop
  commits while transaction 2 still holds its uncommitted money. So that lock, and nothing else, orders the two.

MUTATION: drop `refuse_inactive_equivalents` from `_second_transaction` - the waiting test is red.
"""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text, update

from app.core.ledger.reconciliation import PASSED
from app.core.money_boundary import MoneyBoundary
from app.core.payments import posting
from app.db.journal_tables import debt_journal_entries, debt_operations
from app.db.models.audit_log import IntegrityAuditLog
from app.db.models.equivalent import Equivalent
from app.db.models.transaction import Transaction
from tests.integration.test_p030_s6_concurrency_stand_postgres import (  # noqa: F401 - `rig` is a fixture
    _debts,
    _finish,
    _reconcile,
    _seed,
    rig,
)
from tests.p019_support import wait_until_blocked

from tests.tier_on_a_clone import tier_sessions_on_a_clone  # noqa: E402,F401 - autouse fixture

_AMOUNT = Decimal("10.00")


async def _bound_in_transaction_one(rig):  # noqa: F811
    """The world and the declaration of A -> B -> C, bound and committed with no money moved."""

    eq, people, _lines, _ids = await _seed(
        rig, "ABC", [("B", "A", "100", False), ("C", "B", "100", False)], []
    )
    path = [people[name].pid for name in "ABC"]
    tx_id = str(uuid.uuid4())
    async with rig.sessions() as s:
        await MoneyBoundary.require_read_committed(s, writer="p064_bind")
        declaration = await posting.bind_routes(
            s, tx_id=tx_id, routes=[(path, _AMOUNT)], equivalent_id=eq.id, payer=path[0], payee=path[-1], amount=_AMOUNT
        )
        await s.commit()
    assert [(f.from_id, f.to_id, f.amount) for f in declaration.flows()] == [
        (people["A"].id, people["B"].id, _AMOUNT),
        (people["B"].id, people["C"].id, _AMOUNT),
    ]
    assert await _traces(rig, eq, tx_id) == (0, 0, 0, 0, 0), "binding the routes left a trace in the book"
    return eq, people, declaration


async def _second_transaction(s, eq, people, declaration, *, share_the_equivalent: bool = True) -> None:
    """Duties 1-4 of the caller, then the money. Ends nothing: the test commits or rolls back."""

    flows = declaration.flows()
    boundary = MoneyBoundary(s)
    await MoneyBoundary.require_read_committed(s, writer="p064_apply")
    await boundary.lock_participants({i for f in flows for i in (f.from_id, f.to_id)})
    await boundary.lock_pair_lines({(f.equivalent_id, f.from_id, f.to_id) for f in flows})
    if share_the_equivalent:
        await boundary.refuse_inactive_equivalents(declaration.equivalent_ids())
    path = [people[name].pid for name in "ABC"]
    payload = {
        "from": path[0],
        "to": path[-1],
        "amount": str(_AMOUNT),
        "equivalent": eq.code,
        "routes": [{"path": path, "amount": str(_AMOUNT)}],
    }
    s.add(
        Transaction(
            tx_id=declaration.tx_id, type="PAYMENT", initiator_id=people["A"].id, payload=payload, state="COMMITTED"
        )
    )
    await s.flush()
    await posting.apply_declaration(s, declaration, payload=payload)


async def _traces(rig, eq, tx_id: str) -> tuple[int, int, int, int, int]:  # noqa: F811
    """(debts, PAYMENT envelopes, their journal entries, audit rows, `Transaction` rows), on a new session."""

    async with rig.sessions() as s:
        operations = select(debt_operations.c.id).where(debt_operations.c.identity == tx_id)
        counts = [
            await s.scalar(select(func.count()).select_from(operations.subquery())),
            await s.scalar(
                select(func.count())
                .select_from(debt_journal_entries)
                .where(debt_journal_entries.c.operation_id.in_(operations))
            ),
            await s.scalar(select(func.count(IntegrityAuditLog.id)).where(IntegrityAuditLog.tx_id == tx_id)),
            await s.scalar(select(func.count(Transaction.id)).where(Transaction.tx_id == tx_id)),
        ]
    return (len(await _debts(rig, eq)), *(int(n) for n in counts))


def _expected(people) -> dict:
    return {
        (people["A"].id, people["B"].id): _AMOUNT,
        (people["B"].id, people["C"].id): _AMOUNT,
    }


@pytest.mark.asyncio
async def test_a_declaration_is_applied_in_a_second_transaction_and_the_book_reconciles(rig) -> None:  # noqa: F811
    eq, people, declaration = await _bound_in_transaction_one(rig)
    async with rig.sessions() as s:
        await _second_transaction(s, eq, people, declaration)
        await s.commit()

    assert await _debts(rig, eq) == _expected(people)
    assert await _traces(rig, eq, declaration.tx_id) == (2, 1, 2, 1, 1)
    outcome = await _reconcile(rig, eq)
    assert (outcome.status, outcome.findings) == (PASSED, ()), outcome
    assert outcome.edges_checked == 2 and outcome.entries_read == 2, outcome  # it compared this payment, not nothing


@pytest.mark.asyncio
async def test_a_rollback_of_the_second_transaction_leaves_no_trace(rig) -> None:  # noqa: F811
    eq, people, declaration = await _bound_in_transaction_one(rig)
    async with rig.sessions() as s:
        await _second_transaction(s, eq, people, declaration)
        inside = int(
            await s.scalar(select(func.count(Transaction.id)).where(Transaction.tx_id == declaration.tx_id))
        )
        assert inside == 1, "premise: the second transaction wrote nothing to roll back"
        await s.rollback()

    assert await _debts(rig, eq) == {}
    assert await _traces(rig, eq, declaration.tx_id) == (0, 0, 0, 0, 0)
    assert (await _reconcile(rig, eq)).status == PASSED


async def _stop_against_open_money(rig, *, share_the_equivalent: bool):  # noqa: F811
    """Money applied and NOT committed, then an operator stop in another session. Returns whether the stop was seen
    waiting on the money's backend, whether it had committed before the money did, and the final state."""

    eq, people, declaration = await _bound_in_transaction_one(rig)
    stop_task = None
    async with rig.sessions() as money, rig.sessions() as operator, rig.sessions() as observer:
        try:
            await _second_transaction(money, eq, people, declaration, share_the_equivalent=share_the_equivalent)
            holder = int(await money.scalar(text("SELECT pg_backend_pid()")))
            waiter = int(await operator.scalar(text("SELECT pg_backend_pid()")))

            async def stop() -> None:
                await operator.execute(update(Equivalent).where(Equivalent.id == eq.id).values(is_active=False))
                await operator.commit()

            stop_task = asyncio.create_task(stop())
            if share_the_equivalent:
                waited = await wait_until_blocked(observer, holder_pid=holder, waiter_pid=waiter)
            else:
                await asyncio.wait_for(asyncio.shield(stop_task), timeout=20)
                waited = False
            stopped_first = stop_task.done()
            await money.commit()
            await asyncio.wait_for(asyncio.shield(stop_task), timeout=20)
        finally:
            await money.rollback()
            await _finish(stop_task)
    async with rig.sessions() as s:
        active = await s.scalar(select(Equivalent.is_active).where(Equivalent.id == eq.id))
    return waited, stopped_first, active, await _debts(rig, eq) == _expected(people)


@pytest.mark.asyncio
async def test_a_stop_waits_for_the_second_transaction(rig) -> None:  # noqa: F811
    waited, stopped_first, active, money_landed = await _stop_against_open_money(rig, share_the_equivalent=True)
    assert waited and not stopped_first, "the operator stop did not wait for the open money transaction"
    assert active is False and money_landed


@pytest.mark.asyncio
async def test_control_without_the_equivalent_lock_the_stop_does_not_wait(rig) -> None:  # noqa: F811
    waited, stopped_first, active, money_landed = await _stop_against_open_money(rig, share_the_equivalent=False)
    assert stopped_first and not waited, "another lock already orders the stop: the waiting test proves nothing"
    assert active is False and money_landed
