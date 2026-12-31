"""Debt reconciliation: criterion (a) DETECTION OF CHANGE AROUND THE APPLICATION, and criterion (b)
THE RECORDED CHANGE EQUALS THE RECORDED INTENT, per operation kind.

Programme 015, step 5a (`T1501`, `T1505` criterion (a), `T1508` corruption shapes for (a)) and step 5b
(`T1505` criterion (b), `T1508` shapes for (b)). Decisions: spec.md, "Ключевое ревью шага 5: `ON-TRACK`,
критерий (а) строится как обнаружение", 2026-09-14.

CRITERION (a). For one equivalent, over the UNION of edges that have a current debt, journal entries,
or a baseline offset:

    current debt(edge) - sum of every recorded journal delta(edge) == baseline offset(edge)

plus, per journal row, `amount_after - amount_before == delta`. The row arithmetic is already a CHECK
constraint (`chk_debt_journal_entries_delta_arithmetic`, migration 024), so the check here can only fire
if the constraint is gone - which is a change around the application, the thing criterion (a) exists
to detect. (HISTORY: it was written for SQLite, which bound `Numeric` through float and had no such
CHECK; SQLite left with programme 017.)

CRITERION (b), per operation that touched or named the equivalent, from what the ENVELOPE recorded:

    CLEARING  (intent v1)  FULL RECOMPUTATION. Every cycle edge drops by the cycle minimum; the recorded
                           `clear_amount` must be that minimum; the cycle must be closed; the journal's
                           per-edge delta sum and each edge's first `amount_before` must equal what the
                           recorded pre-amounts imply.
    CLEARING  (intent v2)  FULL RECOMPUTATION of a plan occurrence (programme 023, decision 5). The expected
                           change is derived from the frozen DESCRIPTOR: every declared edge drops by its
                           amount `c` in atoms, `0 < c <= p_e`, nothing else moves, and an edge is deleted
                           exactly when it reaches zero. The envelope's `tx_id` must be the occurrence id the
                           descriptor derives; the descriptor, the intent and `transactions.payload` must name
                           one amount (and the payload the same descriptor); the cycle is one simple directed
                           cycle of unique debts in one equivalent. It proves only that the occurrence did
                           what it declared - never that the plan was optimal.
    PAYMENT   (intent v2)  FULL RECOMPUTATION. The flows are replayed in their recorded order over the
                           recorded pre-state of BOTH directions of every flow pair, with the payment rule
                           re-implemented here in integer atoms (never imported from the engine); the
                           netted per-edge deltas and first `amount_before` must match the journal.
    PAYMENT   (intent v1)  STRUCTURAL ONLY. The envelope carries no pre-state, so nothing is replayed:
                           the intent must parse and every journalled edge must be a direction of a flow
                           pair. It is recorded as `structural_only` and is never a full recomputation.
    SEED, TEST_FIXTURE     NOT EXAMINED. Refused after the baseline (5a), adopted by it before.

and for every examined kind: the envelope's version is one a rule above reads. No rule reads `INJECT` (030
`T3000` DELETE, with the writer): an INJECT envelope that named or touched the equivalent is
`b_version_unsupported`, FAILED and held - the base is reseeded (owner В2/В4); one that did neither is not selected.
The stored intent digest is NOT recomputed: every ledger-relevant change of an intent is refuted by its kind's
rule. Findings of (b) are immutable journal and intent facts, so they are stable fault identities; they enter the
same outcome and the same fingerprint as (a).

ALL ARITHMETIC IS IN INTEGER ATOMS (1e-8) IN PYTHON, never an SQL `SUM`: one exact rule in one place,
whatever the database does with an aggregate (on SQLite, until 017, an aggregate over a `NUMERIC` column
was a float sum, and a float sum is not money evidence).

THE HISTORY IS STREAMED, NOT HELD (047 `T4703`, 2026-10-19). Every journal entry, every envelope and every
`transactions` row of the equivalent is still read and checked one by one, by the same rules; what changed is
only how they are read: through server-side cursors (`_streamed`), `_STREAM_BATCH_ROWS` at a time, inside the
caller's one snapshot. Until then the journal and the envelopes with their decoded intents were materialised
whole, ≈6.5 KB of peak memory per operation (044 stage 2), so one run's peak grew with the history without
bound. The whole history is no longer materialised; what IS retained depends on the number of edges (the per-edge
sums, the debts, the offsets), on the findings - ALL of them stay in memory, `MAX_STORED_FINDINGS` limits only what is
serialised, so a history in which every operation is corrupted still grows with it -, on the batch payloads
(`_STREAM_BATCH_ROWS` rows of a read) and on the largest single operation (criterion (b) holds one envelope and its
entries at a time: `_streamed_criterion_b`, a merge of the envelopes ordered by id with the entries ordered by
operation id). Rows READ still grow with the history - detection reads every entry. The server's work does too: the
ordered reads sort every row of the equivalent before the first batch is returned, bounded per fetch by
`statement_timeout` (spec 047 Changelog, 2026-10-19 fix-delta).

THE THREAT MODEL IS NARROW, AND THE WHOLE OF IT IS STATED. `docs/ru/02-protocol-spec.md` §11.2.1 names
the comparison of `debts` with the history that produced them as the real detector, and §11.6 asks for
periodic checks; this runs after commit, from the scheduled loop only, against independently stored
tables.

    (a) detects: an operator's SQL to one side (`debts` or the journal), a partial restore, a future
        writer that is not instrumented, a journal entry that disappeared or was duplicated.
    (b) detects: a writer that journals a WRONG change faithfully (the `C6` counterexamples), and a
        coordinated rewrite of debts and journal that leaves the recorded intent behind - including
        net-neutral cycle inflation - for the kinds with full recomputation; for v1 payments only an edge
        outside the flow pairs.
    `_correspondence` (030 `F-030-5`) and `_structure` (`F-030-20`) detect: a `transactions` row and an operation
        that disagree (a committed row without its operation, an operation whose row is not committed, a row in
        a shape no writer leaves); a counter-debt or a debt without a live line - states no supported writer leaves.
    None detects: a coordinated rewrite of debts, journal AND intent; an intent rewrite that changes
        nothing a rule reads (a lock id, say); a consistent full
        restore; code that disables this verifier; incorrect opening balances (the baseline adopts, it
        does not certify); a v1 payment that wrote a wrong amount on a named edge; a `transactions` row without an
        operation whose payload names no existing equivalent (no run reads it); a durable `OPEN` envelope.

It is DETECTION, not tamper protection, and nothing downstream may call it more.

THE REACTION (step 5c, `T1516`/`T1546`): a scheduled `FAILED` sets the equivalent's integrity hold, which stops money
at the T1544 boundary - FAIL-CLOSED since 047 `T4704` (2026-10-19): published and held in one transaction, and a
stored `FAILED` left unheld is held without a further pass (`_publish`, `react_to_failed`). Until then the hold waited
for a full confirmation re-run, which one attempt deadline could cut every time. Nothing else: no notification
subsystem, no checkpoint search, no report, no repair, and never an automatic clear - an admin clears it after a later
`PASSED`, re-verifying under the row lock.

THE RESULT IS THREE-VALUED. `FAILED` - the evidence exists and an exact predicate is false.
`UNVERIFIABLE` - required evidence is absent (today: no baseline). `FAILED` dominates when at least one
conclusive contradiction exists. A database or query failure is an ERROR and propagates; it is never
turned into `UNVERIFIABLE`. The result is persisted as its own row (`debt_reconciliation_results`) and
never enters an integrity checkpoint or an audit row.

POST-BASELINE SEED AND TEST_FIXTURE WRITES ARE REFUSED by the book at operation completion
(`app/core/ledger/book.py`, reason `UNVERIFIABLE_WRITER_AFTER_BASELINE`; 018 stage B moved it there from
the deleted listener journal), so they cannot produce a `PASSED` over a change nothing can recompute.
This module still imports neither the book nor any writer: the reference reads the tables.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections import Counter
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, AsyncIterator, Callable, Iterable

from sqlalchemy import and_, exists, insert, or_, select, text, update

from app.core.invariants import InvariantChecker
from app.db.journal_tables import (
    debt_journal_entries,
    debt_operation_equivalents,
    debt_operations,
)
from app.db.models.debt import Debt
from app.db.models.equivalent import Equivalent
from app.db.models.transaction import Transaction
from app.db.reconciliation_tables import (
    debt_reconciliation_baseline_offsets,
    debt_reconciliation_baselines,
    debt_reconciliation_results,
)
from app.db.sqlstate import sqlstate
from app.utils.exceptions import IntegrityViolationException

__all__ = [
    "BaselineAlreadyTaken",
    "BaselineTaken",
    "CRITERION_A",
    "CRITERION_B",
    "FAILED",
    "FULL_RECOMPUTATION",
    "HOLD_ALREADY_HELD",
    "HOLD_EQUIVALENT_GONE",
    "HOLD_METRIC_EVENT",
    "HOLD_NOT_CONFIRMED",
    "HOLD_SET",
    "HoldDecision",
    "NOT_EXAMINED",
    "PASSED",
    "ReconciliationOutcome",
    "ReconciliationReadError",
    "STRUCTURAL_ONLY",
    "UNVERIFIABLE",
    "bound_the_waits",
    "record_outcome",
    "run_scheduled_reconciliation",
    "take_baseline",
    "verify_journal_equals_change",
]

logger = logging.getLogger(__name__)

PASSED = "PASSED"
FAILED = "FAILED"
UNVERIFIABLE = "UNVERIFIABLE"

#: Named for what it is, in the stored record as well as here.
CRITERION_A = "a:journal_equals_change:detection_around_the_application"
CRITERION_B = "b:recorded_change_equals_recorded_intent:per_operation_kind"

#: How much of criterion (b) an operation received. Written into the result so that a PASSED over an
#: operation that could only be checked in part never reads as a full recomputation.
FULL_RECOMPUTATION = "full_recomputation"
STRUCTURAL_ONLY = "structural_only"
NOT_EXAMINED = "not_examined"

#: The levels that LIMIT what a PASSED claims. They enter the fingerprint; `full_recomputation` and
#: `not_examined` do not (see `ReconciliationOutcome.fingerprint`).
_LIMITED_LEVELS = frozenset({STRUCTURAL_ONLY})

#: `(kind, intent_encoding_version)` -> the rule that reads that envelope. Anything else is a finding.
_READABLE_ENVELOPES = {
    ("CLEARING", 1): FULL_RECOMPUTATION,
    ("CLEARING", 2): FULL_RECOMPUTATION,
    ("PAYMENT", 2): FULL_RECOMPUTATION,
    ("PAYMENT", 1): STRUCTURAL_ONLY,
}

#: Written only before a baseline (5a refuses them after one) and adopted by it; nothing recomputes them.
_NOT_EXAMINED_KINDS = frozenset({"SEED", "TEST_FIXTURE"})

#: The stored record keeps the first findings and the total; a catastrophic mismatch must not turn
#: every scheduled run into a megabyte row.
MAX_STORED_FINDINGS = 50

_ATOM_EXPONENT = 8

Edge = tuple[uuid.UUID, uuid.UUID]


class ReconciliationReadError(RuntimeError):
    """A value read back could not be interpreted as money. An error, not `UNVERIFIABLE`."""


class BaselineAlreadyTaken(RuntimeError):
    """The equivalent already has its one baseline. Nothing here re-baselines."""


def _atoms(value: Any, *, what: str) -> int:
    if value is None:
        return 0
    amount = value if isinstance(value, Decimal) else Decimal(str(value))
    if not amount.is_finite():
        raise ReconciliationReadError(
            f"{what} read back as {amount!r}, which is not money"
        )
    scaled = amount.scaleb(_ATOM_EXPONENT)
    integral = scaled.to_integral_value()
    if scaled != integral:
        raise ReconciliationReadError(
            f"{what} {amount} is not a whole number of 1e-8 atoms"
        )
    return int(integral)


def _money_text(atoms: int | None) -> str | None:
    if atoms is None:
        return None
    # Integer arithmetic, so no Decimal context and no exponent notation ("1E-8") can reach the record.
    units, fraction = divmod(abs(atoms), 10**_ATOM_EXPONENT)
    return f"{'-' if atoms < 0 else ''}{units}.{fraction:08d}"


def _edge_key(edge: Edge) -> tuple[bytes, bytes]:
    return (edge[0].bytes, edge[1].bytes)


@dataclass(frozen=True)
class ReconciliationOutcome:
    """One equivalent's verdict over criteria (a) and (b), and the evidence behind it."""

    equivalent_id: uuid.UUID
    findings: tuple[dict[str, Any], ...]
    missing_evidence: tuple[str, ...]
    edges_checked: int
    entries_read: int
    #: `(level, operation kind, count)` for criterion (b), sorted. Empty when no operation was read.
    criterion_b_coverage: tuple[tuple[str, str, int], ...] = ()
    #: 030 `F-030-5`: rows of `transactions` read, and those that met their operation (anti-vacuum).
    transactions_read: int = 0
    transaction_pairs: int = 0

    @property
    def status(self) -> str:
        # FAILED dominates: a conclusive contradiction stays conclusive whatever else is missing.
        if self.findings:
            return FAILED
        if self.missing_evidence:
            return UNVERIFIABLE
        return PASSED

    def _criterion_b_limited(self) -> list[str]:
        return sorted(
            f"{level}:{kind}"
            for level, kind, count in self.criterion_b_coverage
            if count and level in _LIMITED_LEVELS
        )

    def detail(self) -> dict[str, Any]:
        coverage: dict[str, dict[str, int]] = {}
        for level, kind, count in self.criterion_b_coverage:
            coverage.setdefault(level, {})[kind] = count
        return {
            "criterion": CRITERION_A,
            "edges_checked": self.edges_checked,
            "entries_read": self.entries_read,
            "missing_evidence": list(self.missing_evidence),
            "findings_total": len(self.findings),
            "findings": list(self.findings[:MAX_STORED_FINDINGS]),
            "criterion_b": {
                "criterion": CRITERION_B,
                "operations_examined": sum(
                    count
                    for level, _kind, count in self.criterion_b_coverage
                    if level != NOT_EXAMINED
                ),
                "coverage": coverage,
                # What a PASSED here does NOT claim: operations checked only structurally or in part.
                "limited": self._criterion_b_limited(),
            },
            "correspondence": {
                "transactions_read": self.transactions_read,
                "transaction_pairs": self.transaction_pairs,
            },
        }

    def fingerprint(self) -> str:
        """sha256 over the status, the missing evidence, the FAULT IDENTITY of every finding, and the
        LIMITS of criterion (b).

        Two observations with the same fingerprint are the same verdict; a different one is a transition
        and gets a row of its own (`record_outcome`). Every finding counts, sorted and not capped.

        IDENTITY, NOT AMOUNTS. An `edge_residual` is identified by its edge and its `unexplained`
        amount; an `entry_arithmetic` by the journal row, which is immutable. `current_debt` and
        `journal_delta_sum` are deliberately NOT hashed: a legitimate journalled payment on an edge that
        is already FAILED moves both and leaves the fault exactly as it was, and hashing them would store
        a new row for every such payment. So the latest row's `detail` shows the amounts AS FIRST
        OBSERVED, and its `last_checked_at` says the same fault is still present. Every criterion (b)
        finding is built from the envelope and its entries, which are immutable, so all of its fields
        are identity.

        THE LIMITS OF (b) ARE HASHED AND THE COUNTS ARE NOT (step 5b). The row's `detail` is the verdict
        as first observed, so a PASSED stored before the first v1 payment or inject would otherwise keep
        saying nothing about them for as long as the status stays PASSED. `limited` - the level
        `structural_only`, per kind, that occurs at all - changes only when such a kind first
        appears, which bounds the transitions; operation counts (and the correspondence counts) change
        with every payment and are not hashed.
        """

        def _canonical(value: Any) -> str:
            return json.dumps(value, sort_keys=True, separators=(",", ":"))

        return hashlib.sha256(
            _canonical(
                {
                    "status": self.status,
                    "missing_evidence": sorted(self.missing_evidence),
                    "findings": sorted(
                        _canonical(_fault_identity(finding))
                        for finding in self.findings
                    ),
                    "criterion_b_limited": self._criterion_b_limited(),
                }
            ).encode("utf-8")
        ).hexdigest()


#: The fields that identify a fault, per finding kind. An unknown kind is identified by all of its fields,
#: which errs towards storing a transition rather than hiding one.
_FAULT_IDENTITY_FIELDS = {
    "edge_residual": ("kind", "debtor_id", "creditor_id", "unexplained"),
    "entry_arithmetic": ("kind", "entry_id"),
    "b_intent_malformed": ("kind", "operation_id", "reason"),
    "b_version_unsupported": ("kind", "operation_id", "intent_encoding_version"),
    "b_delta_mismatch": (
        "kind",
        "operation_id",
        "debtor_id",
        "creditor_id",
        "expected_delta",
        "recorded_delta",
    ),
    "b_prestate_mismatch": (
        "kind",
        "operation_id",
        "debtor_id",
        "creditor_id",
        "recorded_prestate",
        "journal_amount_before",
    ),
    "b_payment_v1_structure": (
        "kind",
        "operation_id",
        "rule",
        "debtor_id",
        "creditor_id",
    ),
    "b_clearing_v2_effect": (
        "kind",
        "operation_id",
        "rule",
        "debtor_id",
        "creditor_id",
    ),
    "tx_operation_correspondence": ("kind", "rule", "tx_id", "operation_id"),
    "debt_counter_debt": ("kind", "participant_a", "participant_b"),
    "debt_without_a_live_line": ("kind", "debtor_id", "creditor_id"),
}


def _fault_identity(finding: dict[str, Any]) -> dict[str, Any]:
    fields = _FAULT_IDENTITY_FIELDS.get(finding.get("kind"), tuple(sorted(finding)))
    return {field: finding.get(field) for field in fields}


@dataclass(frozen=True)
class _Entry:
    """One journal row as criterion (b) reads it: atoms, and `amount_before` as recorded (None for I)."""

    ordinal: int
    debtor_id: uuid.UUID
    creditor_id: uuid.UUID
    effect: str
    amount_before: int | None
    delta: int


#: 047 `T4703`: rows per round trip of the verifier's streamed reads, and so the most rows of one read held at once.
#: An envelope row carries its decoded intent (≈6.5 KB per operation measured in 044 stage 2, the journal and
#: transaction rows far less), so a batch of envelopes of that size is ≈1.7 MB - more if one intent is larger; the round
#: trips it adds are ≈1 per 256 rows.
_STREAM_BATCH_ROWS = 256


async def _streamed(session: Any, statement: Any) -> AsyncIterator[Any]:
    """The rows of `statement`, one by one, through a server-side cursor - never the whole result at once.

    It runs in the caller's transaction, so every streamed read of one verification sees the caller's one snapshot
    (`open_verification_snapshot`, the reaction's REPEATABLE READ, or the clear's row lock), as the materialised
    reads did; `bound_the_waits` applies to it as to any statement of the transaction. Callers use
    `contextlib.aclosing`, so a cursor left unfinished is closed before the transaction goes on.
    """

    result = await session.stream(
        statement.execution_options(yield_per=_STREAM_BATCH_ROWS)
    )
    try:
        async for partition in result.partitions():
            for row in partition:
                yield row
    finally:
        await result.close()


async def _journal_sums(
    session: Any, equivalent_id: uuid.UUID
) -> tuple[dict[Edge, int], list[dict], int]:
    """Per-edge sum of every recorded delta, the rows that contradict their own arithmetic, and the row count.

    Every row is read and checked, streamed (`_streamed`): what is held is one sum per edge and the
    contradictions. Criterion (b) reads the same rows again, per operation, in the same snapshot (`_streamed_criterion_b`);
    until 047 `T4703` this one read also grouped every row by operation for it, which held the whole journal.
    """

    entries = debt_journal_entries.c
    statement = select(
        entries.id,
        entries.debtor_id,
        entries.creditor_id,
        entries.amount_before,
        entries.amount_after,
        entries.delta,
    ).where(entries.equivalent_id == equivalent_id)

    sums: dict[Edge, int] = {}
    contradictions: list[dict[str, Any]] = []
    count = 0
    async with aclosing(_streamed(session, statement)) as rows:
        async for row in rows:
            count += 1
            before = (
                None
                if row.amount_before is None
                else _atoms(row.amount_before, what="amount_before")
            )
            after = (
                None
                if row.amount_after is None
                else _atoms(row.amount_after, what="amount_after")
            )
            delta = _atoms(row.delta, what="delta")
            if (after or 0) - (before or 0) != delta:
                contradictions.append(
                    {
                        "kind": "entry_arithmetic",
                        "entry_id": str(row.id),
                        "debtor_id": str(row.debtor_id),
                        "creditor_id": str(row.creditor_id),
                        "amount_before": _money_text(before),
                        "amount_after": _money_text(after),
                        "delta": _money_text(delta),
                    }
                )
            edge = (row.debtor_id, row.creditor_id)
            sums[edge] = sums.get(edge, 0) + delta
    return sums, contradictions, count


async def _current_debts(session: Any, equivalent_id: uuid.UUID) -> dict[Edge, int]:
    rows = (
        await session.execute(
            select(Debt.debtor_id, Debt.creditor_id, Debt.amount).where(
                Debt.equivalent_id == equivalent_id
            )
        )
    ).all()
    debts: dict[Edge, int] = {}
    for debtor_id, creditor_id, amount in rows:
        edge = (debtor_id, creditor_id)
        # Accumulated rather than assigned, so a duplicated edge row could never hide one of its halves.
        debts[edge] = debts.get(edge, 0) + _atoms(amount, what="debts.amount")
    return debts


async def _has_baseline(session: Any, equivalent_id: uuid.UUID) -> bool:
    found = (
        await session.execute(
            select(debt_reconciliation_baselines.c.equivalent_id).where(
                debt_reconciliation_baselines.c.equivalent_id == equivalent_id
            )
        )
    ).first()
    return found is not None


# ==================================================================================================
# Criterion (b)
# ==================================================================================================


def _here(equivalent_id: uuid.UUID) -> Any:
    """An operation is HERE when it NAMED this equivalent (`debt_operation_equivalents`, written at completion for
    the intent's equivalents and the touched ones - so an operation whose entries here went missing is still found
    and recomputed against nothing) or has an entry in it (the journal's own foreign key).
    """

    ops = debt_operations.c
    named = select(debt_operation_equivalents.c.operation_id).where(
        debt_operation_equivalents.c.equivalent_id == equivalent_id
    )
    touched = select(debt_journal_entries.c.operation_id).where(
        debt_journal_entries.c.equivalent_id == equivalent_id
    )
    return or_(ops.id.in_(named), ops.id.in_(touched))


def _operations(equivalent_id: uuid.UUID) -> Any:
    """Every envelope that is here (`_here`), in ONE statement, ordered by id - the order criterion (b) examines
    them in (PostgreSQL orders `uuid` bytewise, as `uuid.UUID` compares) and the order `_streamed_criterion_b` merges on.
    """

    ops = debt_operations.c
    transactions = Transaction.__table__
    return (
        select(
            ops.id,
            ops.kind,
            ops.tx_id,
            ops.intent,
            ops.intent_digest,
            ops.intent_encoding_version,
            # What the transaction row says the operation was - read for CLEARING intent v2 only,
            # which checks it against the envelope; NULL for every other envelope, so the scheduled
            # run does not carry every payment's payload.
            transactions.c.payload.label("tx_payload"),
        )
        .select_from(
            debt_operations.outerjoin(
                transactions,
                and_(
                    transactions.c.tx_id == ops.tx_id,
                    ops.kind == "CLEARING",
                    ops.intent_encoding_version == 2,
                ),
            )
        )
        .where(_here(equivalent_id))
        .order_by(ops.id)
    )


def _entries_by_operation(equivalent_id: uuid.UUID) -> Any:
    """This equivalent's journal rows as criterion (b) reads them, ordered by operation id (`_streamed_criterion_b`).

    A row without an operation id exists only if the column's NOT NULL was dropped; no envelope has that id, so the
    grouping by operation never handed it to a rule, and it is left out here too (criterion (a) has read it).
    """

    entries = debt_journal_entries.c
    return (
        select(
            entries.operation_id,
            entries.ordinal,
            entries.debtor_id,
            entries.creditor_id,
            entries.effect,
            entries.amount_before,
            entries.delta,
        )
        .where(
            entries.equivalent_id == equivalent_id, entries.operation_id.is_not(None)
        )
        .order_by(entries.operation_id)
    )


def _entry(row: Any) -> _Entry:
    """One journal row in atoms, by the same `_atoms` rule as `_journal_sums` (which has already read it once)."""

    return _Entry(
        ordinal=int(row.ordinal),
        debtor_id=row.debtor_id,
        creditor_id=row.creditor_id,
        effect=str(row.effect),
        amount_before=(
            None
            if row.amount_before is None
            else _atoms(row.amount_before, what="amount_before")
        ),
        delta=_atoms(row.delta, what="delta"),
    )


def _intent_atoms(value: Any) -> int | None:
    """An amount written in an intent, as atoms - or None when it is not exactly representable money."""

    if isinstance(value, bool) or value is None:
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite():
        return None
    scaled = amount.scaleb(_ATOM_EXPONENT)
    integral = scaled.to_integral_value()
    if scaled != integral:
        return None
    return int(integral)


def _intent_uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


class _Malformed(Exception):
    """The intent cannot be read by its kind's rule. Carried as a finding, never raised out."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _finding(kind: str, op: Any, **fields: Any) -> dict[str, Any]:
    return {
        "kind": kind,
        "operation_id": str(op.id),
        "operation_kind": op.kind,
        **fields,
    }


def _apply_payment_flow(
    state: dict[Edge, int], sender: uuid.UUID, receiver: uuid.UUID, amount: int
) -> None:
    """The documented payment rule, in integer atoms, written here and NOT imported from the engine.

    Reduce the receiver's debt to the sender first, put what remains on the sender's debt to the
    receiver, then net a mutual pair. Importing `PaymentEngine._apply_flow` would check a wrong writer
    against itself.
    """

    remaining = amount
    reverse = state.get((receiver, sender), 0)
    if reverse > 0:
        reduction = min(remaining, reverse)
        state[(receiver, sender)] = reverse - reduction
        remaining -= reduction
    if remaining > 0:
        state[(sender, receiver)] = state.get((sender, receiver), 0) + remaining
    forward = state.get((sender, receiver), 0)
    reverse = state.get((receiver, sender), 0)
    if forward > 0 and reverse > 0:
        net = min(forward, reverse)
        state[(sender, receiver)] = forward - net
        state[(receiver, sender)] = reverse - net


def _journal_by_edge(entries: list[_Entry]) -> tuple[dict[Edge, int], dict[Edge, int]]:
    """Per edge: the operation's delta sum, and `amount_before` of its FIRST entry (an insert's is 0)."""

    sums: dict[Edge, int] = {}
    first: dict[Edge, tuple[int, int]] = {}
    for entry in entries:
        edge = (entry.debtor_id, entry.creditor_id)
        sums[edge] = sums.get(edge, 0) + entry.delta
        if edge not in first or entry.ordinal < first[edge][0]:
            first[edge] = (entry.ordinal, entry.amount_before or 0)
    return sums, {edge: before for edge, (_ordinal, before) in first.items()}


def _compare_recomputation(
    op: Any, entries: list[_Entry], expected: dict[Edge, int], prestate: dict[Edge, int]
) -> list[dict[str, Any]]:
    """The journal of ONE operation against its recomputation: delta sums, and where each edge started."""

    recorded, first_before = _journal_by_edge(entries)
    findings: list[dict[str, Any]] = []
    for edge in sorted(set(expected) | set(recorded), key=_edge_key):
        want, have = expected.get(edge, 0), recorded.get(edge, 0)
        if want != have:
            findings.append(
                _finding(
                    "b_delta_mismatch",
                    op,
                    debtor_id=str(edge[0]),
                    creditor_id=str(edge[1]),
                    expected_delta=_money_text(want),
                    recorded_delta=_money_text(have),
                )
            )
    for edge in sorted(first_before, key=_edge_key):
        if prestate.get(edge) != first_before[edge]:
            findings.append(
                _finding(
                    "b_prestate_mismatch",
                    op,
                    debtor_id=str(edge[0]),
                    creditor_id=str(edge[1]),
                    recorded_prestate=_money_text(prestate.get(edge)),
                    journal_amount_before=_money_text(first_before[edge]),
                )
            )
    return findings


def _require_tx_id(op: Any, intent: dict[str, Any]) -> None:
    if intent.get("tx_id") != op.tx_id:
        raise _Malformed("tx_id_differs_from_the_envelope")


def _clearing(
    op: Any, intent: dict[str, Any], entries: list[_Entry], equivalent_id: uuid.UUID
) -> list:
    _require_tx_id(op, intent)
    cycle = intent.get("cycle")
    clear = _intent_atoms(intent.get("clear_amount"))
    cycle_equivalent = _intent_uuid(intent.get("equivalent_id"))
    if (
        not isinstance(cycle, list)
        or len(cycle) < 2
        or clear is None
        or clear <= 0
        or cycle_equivalent is None
    ):
        raise _Malformed("clearing_intent_shape")
    pre: dict[Edge, int] = {}
    for item in cycle:
        if not isinstance(item, dict):
            raise _Malformed("clearing_intent_shape")
        debtor, creditor = _intent_uuid(item.get("debtor_id")), _intent_uuid(
            item.get("creditor_id")
        )
        amount = _intent_atoms(item.get("amount"))
        if (
            debtor is None
            or creditor is None
            or debtor == creditor
            or amount is None
            or amount <= 0
        ):
            raise _Malformed("clearing_intent_shape")
        if (debtor, creditor) in pre:
            raise _Malformed("clearing_cycle_repeats_an_edge")
        pre[(debtor, creditor)] = amount

    findings: list[dict[str, Any]] = []
    # A cycle: every participant owes on exactly as many of its edges as it is owed on. Otherwise
    # reducing every edge by one amount moves net positions, which a clearing may never do.
    if Counter(debtor for debtor, _ in pre) != Counter(creditor for _, creditor in pre):
        findings.append(
            _finding("b_intent_malformed", op, reason="clearing_cycle_is_not_closed")
        )
    # The documented rule is the cycle minimum; the writer's own number is checked, not trusted.
    minimum = min(pre.values())
    if clear != minimum:
        findings.append(
            _finding(
                "b_intent_malformed", op, reason="clear_amount_is_not_the_cycle_minimum"
            )
        )

    here = cycle_equivalent == equivalent_id
    expected = {edge: -minimum for edge in pre} if here else {}
    return findings + _compare_recomputation(op, entries, expected, pre if here else {})


#: The v2 occurrence namespace, COPIED here rather than imported: the verifier derives the occurrence id from
#: the descriptor with its own copy of the rule (programme 023, decision 6), so a writer that derived it
#: wrongly is not checked against itself. `tests/unit/test_p023_b_clearing_intent_v2_rule.py` holds the two
#: copies to one answer.
_CLEARING_V2_OCCURRENCE_NAMESPACE = uuid.UUID("5f3c2e7a-0d6b-4a53-9e8f-023b00000002")


def _clearing_v2_occurrence_id(
    plan_id: uuid.UUID, equivalent_id: uuid.UUID, ordinal: int
) -> str:
    return str(
        uuid.uuid5(
            _CLEARING_V2_OCCURRENCE_NAMESPACE, f"{plan_id}:{equivalent_id}:{ordinal}"
        )
    )


def _descriptor_atoms(value: Any) -> int | None:
    """The descriptor's amount: a decimal-digit string of a positive integer, nothing else."""

    if not isinstance(value, str) or not value.isascii() or not value.isdigit():
        return None
    atoms = int(value)
    return atoms if atoms > 0 else None


def _clearing_v2(
    op: Any, intent: dict[str, Any], entries: list[_Entry], equivalent_id: uuid.UUID
) -> list:
    """CLEARING intent v2: a plan occurrence did exactly what its descriptor declared (spec 023, decision 5)."""

    _require_tx_id(op, intent)
    descriptor = intent.get("occurrence")
    if not isinstance(descriptor, dict) or descriptor.get("version") != 2:
        raise _Malformed("clearing_v2_descriptor_shape")
    plan_id = _intent_uuid(descriptor.get("plan_id"))
    occurrence_equivalent = _intent_uuid(descriptor.get("equivalent_id"))
    ordinal = descriptor.get("ordinal")
    raw_ids = descriptor.get("debt_ids")
    if (
        plan_id is None
        or occurrence_equivalent is None
        or isinstance(ordinal, bool)
        or not isinstance(ordinal, int)
        or ordinal < 0
        or not isinstance(raw_ids, list)
        or len(raw_ids) < 3
    ):
        raise _Malformed("clearing_v2_descriptor_shape")
    debt_ids = [_intent_uuid(value) for value in raw_ids]
    if any(debt_id is None for debt_id in debt_ids):
        raise _Malformed("clearing_v2_descriptor_shape")
    if len(set(debt_ids)) != len(debt_ids):
        raise _Malformed("clearing_v2_debt_ids_repeat")
    # (1) A positive whole number of atoms, fixed in the descriptor. It is the amount every expected delta
    # below is derived from - never the intent's `clear_amount`, never the journal.
    c = _descriptor_atoms(descriptor.get("amount_atoms"))
    if c is None:
        raise _Malformed("clearing_v2_amount_is_not_positive_atoms")

    cycle = intent.get("cycle")
    cycle_equivalent = _intent_uuid(intent.get("equivalent_id"))
    if not isinstance(cycle, list) or cycle_equivalent is None:
        raise _Malformed("clearing_v2_intent_shape")
    order: list[Edge] = []
    pre: dict[Edge, int] = {}
    recorded_ids: list[uuid.UUID | None] = []
    for item in cycle:
        if not isinstance(item, dict):
            raise _Malformed("clearing_v2_intent_shape")
        debtor, creditor = _intent_uuid(item.get("debtor_id")), _intent_uuid(
            item.get("creditor_id")
        )
        amount = _intent_atoms(item.get("amount"))
        if debtor is None or creditor is None or debtor == creditor or amount is None:
            raise _Malformed("clearing_v2_intent_shape")
        if (debtor, creditor) in pre:
            raise _Malformed("clearing_cycle_repeats_an_edge")
        order.append((debtor, creditor))
        pre[(debtor, creditor)] = amount
        recorded_ids.append(_intent_uuid(item.get("debt_id")))

    findings: list[dict[str, Any]] = []

    def _malformed(reason: str) -> None:
        findings.append(_finding("b_intent_malformed", op, reason=reason))

    # The identity: the envelope is the occurrence its descriptor names, and nothing else.
    if op.tx_id != _clearing_v2_occurrence_id(plan_id, occurrence_equivalent, ordinal):
        _malformed("clearing_v2_tx_id_is_not_the_occurrence_of_the_descriptor")
    # (2) One equivalent; the recorded cycle is the descriptor's debts in its order; one simple directed cycle.
    if occurrence_equivalent != cycle_equivalent:
        _malformed("clearing_v2_equivalent_differs_from_the_descriptor")
    if recorded_ids != debt_ids:
        _malformed("clearing_v2_cycle_differs_from_the_descriptor")
    debtors = [debtor for debtor, _ in order]
    closed = all(
        order[k][1] == order[(k + 1) % len(order)][0] for k in range(len(order))
    )
    if not closed or len(set(debtors)) != len(debtors):
        _malformed("clearing_v2_not_one_simple_directed_cycle")
    # (3) Every locked pre-amount positive and at least `c`.
    if any(amount <= 0 or c > amount for amount in pre.values()):
        _malformed("clearing_v2_amount_exceeds_an_edge")
    # (4) One amount in the descriptor, the intent and the transaction row, and one descriptor in both.
    if _intent_atoms(intent.get("clear_amount")) != c:
        _malformed("clearing_v2_intent_amount_differs_from_the_descriptor")
    payload = getattr(op, "tx_payload", None)
    if isinstance(payload, (str, bytes)):
        try:
            payload = json.loads(payload)
        except ValueError:
            payload = None
    if not isinstance(payload, dict) or payload.get("occurrence") != descriptor:
        _malformed("clearing_v2_payload_descriptor_differs")
    if not isinstance(payload, dict) or _intent_atoms(payload.get("amount")) != c:
        _malformed("clearing_v2_payload_amount_differs_from_the_descriptor")

    here = cycle_equivalent == equivalent_id
    # (5) Exactly the declared change, from the frozen descriptor: -c on each declared edge, nothing else;
    # and (6) the recorded pre-state against where the journal says each edge started.
    expected = {edge: -c for edge in pre} if here else {}
    findings += _compare_recomputation(op, entries, expected, pre if here else {})
    if here:
        effects: dict[Edge, set[str]] = {}
        for entry in entries:
            effects.setdefault((entry.debtor_id, entry.creditor_id), set()).add(
                entry.effect
            )
        for edge in order:
            deleted = "D" in effects.get(edge, set())
            if pre[edge] - c == 0 and not deleted:
                rule = "not_deleted_at_zero"
            elif pre[edge] - c != 0 and deleted:
                rule = "deleted_above_zero"
            else:
                continue
            findings.append(
                _finding(
                    "b_clearing_v2_effect",
                    op,
                    rule=rule,
                    debtor_id=str(edge[0]),
                    creditor_id=str(edge[1]),
                )
            )
    return findings


def _payment_flows(
    intent: dict[str, Any]
) -> list[tuple[uuid.UUID, uuid.UUID, int, uuid.UUID]]:
    locks = intent.get("locks")
    if not isinstance(locks, list) or not locks:
        raise _Malformed("payment_intent_shape")
    flows = []
    for lock in locks:
        raw = lock.get("flows") if isinstance(lock, dict) else None
        if not isinstance(raw, list) or not raw:
            raise _Malformed("payment_intent_shape")
        for flow in raw:
            if not isinstance(flow, dict):
                raise _Malformed("payment_intent_shape")
            sender, receiver = _intent_uuid(flow.get("from")), _intent_uuid(
                flow.get("to")
            )
            amount, flow_equivalent = _intent_atoms(flow.get("amount")), _intent_uuid(
                flow.get("equivalent")
            )
            if (
                sender is None
                or receiver is None
                or sender == receiver
                or amount is None
                or amount <= 0
                or flow_equivalent is None
            ):
                raise _Malformed("payment_intent_shape")
            flows.append((sender, receiver, amount, flow_equivalent))
    return flows


def _payment_v2(
    op: Any, intent: dict[str, Any], entries: list[_Entry], equivalent_id: uuid.UUID
) -> list:
    _require_tx_id(op, intent)
    flows = [(s, r, a) for s, r, a, e in _payment_flows(intent) if e == equivalent_id]
    raw_prestate = intent.get("prestate")
    if not isinstance(raw_prestate, list):
        raise _Malformed("payment_prestate_shape")
    prestate: dict[Edge, int] = {}
    for item in raw_prestate:
        if not isinstance(item, dict):
            raise _Malformed("payment_prestate_shape")
        item_equivalent = _intent_uuid(item.get("equivalent"))
        debtor, creditor = _intent_uuid(item.get("debtor")), _intent_uuid(
            item.get("creditor")
        )
        amount = _intent_atoms(item.get("amount"))
        if (
            item_equivalent is None
            or debtor is None
            or creditor is None
            or amount is None
            or amount < 0
        ):
            raise _Malformed("payment_prestate_shape")
        if item_equivalent != equivalent_id:
            continue
        if (debtor, creditor) in prestate:
            raise _Malformed("payment_prestate_repeats_an_edge")
        prestate[(debtor, creditor)] = amount

    # BOTH directions of every flow pair, and nothing else: the rule reads both, so a missing direction
    # is not a zero this verifier may assume.
    pairs = {edge for s, r, _a in flows for edge in ((s, r), (r, s))}
    if set(prestate) != pairs:
        raise _Malformed("payment_prestate_is_not_both_directions_of_the_flow_pairs")

    state = dict(prestate)
    for sender, receiver, amount in flows:
        _apply_payment_flow(state, sender, receiver, amount)
    expected = {
        edge: state[edge] - prestate[edge]
        for edge in state
        if state[edge] != prestate[edge]
    }
    return _compare_recomputation(op, entries, expected, prestate)


def _payment_v1(
    op: Any, intent: dict[str, Any], entries: list[_Entry], equivalent_id: uuid.UUID
) -> list:
    _require_tx_id(op, intent)
    pairs = {
        edge
        for s, r, _a, e in _payment_flows(intent)
        if e == equivalent_id
        for edge in ((s, r), (r, s))
    }
    return [
        _finding(
            "b_payment_v1_structure",
            op,
            rule="entry_outside_the_flow_pairs",
            debtor_id=str(edge[0]),
            creditor_id=str(edge[1]),
        )
        for edge in sorted(
            {(e.debtor_id, e.creditor_id) for e in entries} - pairs, key=_edge_key
        )
    ]


_RULES = {
    ("CLEARING", 1): _clearing,
    ("CLEARING", 2): _clearing_v2,
    ("PAYMENT", 2): _payment_v2,
    ("PAYMENT", 1): _payment_v1,
}


def _examine_operation(
    op: Any,
    entries: list[_Entry],
    equivalent_id: uuid.UUID,
    coverage: Counter[tuple[str, str]],
) -> list[dict[str, Any]]:
    """Criterion (b) for ONE envelope and its entries in this equivalent; counts its level into `coverage`."""

    kind = str(op.kind)
    if kind in _NOT_EXAMINED_KINDS:
        coverage[(NOT_EXAMINED, kind)] += 1
        return []
    version = int(op.intent_encoding_version)
    level = _READABLE_ENVELOPES.get((kind, version))
    if level is None:
        return [_finding("b_version_unsupported", op, intent_encoding_version=version)]
    coverage[(level, kind)] += 1

    intent = op.intent
    if not isinstance(intent, dict):
        return [_finding("b_intent_malformed", op, reason="intent_is_not_an_object")]
    # NO DIGEST RECOMPUTATION HERE, by coordinator decision (step 5b review round, D1). The stored
    # digest and the writer are unchanged. WHAT THAT GIVES UP, exactly: for CLEARING and PAYMENT v2 an
    # intent rewrite is still caught, because their rules read every ledger-relevant field of the
    # intent and recompute against the journal; what is lost there is only a rewrite of a field no
    # rule reads (a lock id). For PAYMENT v1 (structural only), an independent
    # rewrite of the intent is NOT detected - its rule cannot recompute what the intent says. That
    # is accepted under the threat model: this is detection around the application, and a rewrite
    # of the intent that also moved the ledger remains a coordinated rewrite, outside it.
    try:
        return list(_RULES[(kind, version)](op, intent, entries, equivalent_id))
    except _Malformed as malformed:
        return [_finding("b_intent_malformed", op, reason=malformed.reason)]


def _criterion_b(
    equivalent_id: uuid.UUID,
    operations: list[Any],
    entries_by_operation: dict[uuid.UUID, list[_Entry]],
) -> tuple[list[dict[str, Any]], tuple[tuple[str, str, int], ...]]:
    """Criterion (b) over envelopes and entries already in hand, examined in id order - the rule-level entry point
    (`tests/unit/test_p023_b_clearing_intent_v2_rule.py`). The verifier itself streams (`_streamed_criterion_b`) and
    examines each envelope by the same `_examine_operation`."""

    findings: list[dict[str, Any]] = []
    coverage: Counter[tuple[str, str]] = Counter()
    for op in sorted(operations, key=lambda row: row.id.bytes):
        findings.extend(
            _examine_operation(
                op, entries_by_operation.get(op.id, []), equivalent_id, coverage
            )
        )
    return findings, tuple(
        sorted((level, kind, count) for (level, kind), count in coverage.items())
    )


async def _in_operation_order(journal: AsyncIterator[Any]) -> AsyncIterator[Any]:
    """The journal rows as they come, refusing any row whose operation id is below the previous row's."""

    previous: uuid.UUID | None = None
    async for row in journal:
        if previous is not None and row.operation_id < previous:
            raise ReconciliationReadError(
                f"journal rows read out of operation order: {row.operation_id} after {previous}"
            )
        previous = row.operation_id
        yield row


async def _drain(rows: AsyncIterator[Any]) -> None:
    async for _row in rows:
        pass


async def _streamed_criterion_b(
    session: Any, equivalent_id: uuid.UUID
) -> tuple[list[dict[str, Any]], tuple[tuple[str, str, int], ...]]:
    """Criterion (b) over every envelope that is here, ONE envelope and its entries in memory at a time.

    A MERGE of two streams of the caller's snapshot: the envelopes ordered by id (`_operations`) and this
    equivalent's journal rows ordered by operation id (`_entries_by_operation`). Each envelope receives exactly the
    rows whose `operation_id` is its id - what the grouping by operation gave it until 047 `T4703` - and an envelope
    without rows here receives none. A row whose operation is not among the envelopes (possible only with the
    foreign key off) is passed over here, as the grouping left it unread; criterion (a) has counted and summed it
    (`_journal_sums`). The envelopes are examined in id order, as the sort by `id.bytes` examined them.

    THE ORDER GUARD (047 `T4703`, fix-delta after §15): the merge is sound only over the order it assumes, so a stream
    out of it is an error (`ReconciliationReadError`), never a verdict. Detected exactly: two envelopes whose ids do not
    strictly increase, and ANY two consecutive journal rows whose operation id decreases - every row of the journal
    stream passes `_in_operation_order`, and the rows left after the last envelope are read to the end
    (`_drain`), so a disorder hidden behind a row ahead of every envelope is still reached. Findings computed before
    the disorder is reached are discarded with the error. Not detected: a stream that is ordered but incomplete or
    altered (that is the query's, and the snapshot's, to get right).
    """

    findings: list[dict[str, Any]] = []
    coverage: Counter[tuple[str, str]] = Counter()
    async with (
        aclosing(_streamed(session, _operations(equivalent_id))) as operations,
        aclosing(_streamed(session, _entries_by_operation(equivalent_id))) as journal,
        aclosing(_in_operation_order(journal)) as rows,
    ):
        previous_op: uuid.UUID | None = None
        pending = await anext(rows, None)
        async for op in operations:
            if previous_op is not None and not previous_op < op.id:
                raise ReconciliationReadError(
                    f"envelopes read out of id order: {op.id} after {previous_op}"
                )
            previous_op = op.id
            entries: list[_Entry] = []
            while pending is not None and pending.operation_id <= op.id:
                if pending.operation_id == op.id:
                    entries.append(_entry(pending))
                pending = await anext(rows, None)
            findings.extend(_examine_operation(op, entries, equivalent_id, coverage))
        # The rows after the last envelope belong to no envelope here (criterion (b) reads none of them, as before), but
        # their ORDER is still checked: a row ahead of every envelope stops the merge from advancing, and the disorder
        # it hides lies in this suffix. Ordered as the query asks, the suffix is empty or orphans only.
        await _drain(rows)
    return findings, tuple(
        sorted((level, kind, count) for (level, kind), count in coverage.items())
    )


#: The operation kinds that are protocol transactions and own a `tx_id` (`chk_debt_operations_tx_id_iff_kind`).
#: SEED and TEST_FIXTURE are initial state, not transactions, and have no row to correspond to.
_TX_KINDS = ("PAYMENT", "CLEARING")


async def _correspondence(
    session: Any, equivalent_id: uuid.UUID
) -> tuple[list[dict[str, Any]], int, int]:
    """030 `F-030-5`: every `transactions` row of this equivalent against its operation, both directions.

    A row is this equivalent's when its payload names it (the code, or the id a clearing without a loaded
    equivalent writes) OR its operation is here, so a row whose payload disagrees with its operation is read too.
    ONE statement inside the verifier's one snapshot - a row and its envelope commit together, so both or neither.
    The shapes the two writers leave, and nothing else: a payment row is inserted terminal
    (`chk_transaction_payment_terminal`) - `COMMITTED` with its envelope, or `ABORTED` as a stored refusal with
    none (`record_definitive_refusal`); a clearing row goes `NEW` -> `COMMITTED` inside one transaction
    (`ClearingService`), so only `COMMITTED` is ever durable; no writer leaves the other five types.

    The rows are streamed (047 `T4703`). An envelope that is here meets a row of this read exactly when a
    `transactions` row carries its `tx_id` - the outer join hands that row its envelope, and `here` selects it - so
    the envelopes no row met are read by that predicate in a second statement of the same snapshot, `NOT EXISTS`,
    instead of collecting every met envelope id (which held one id per operation of the history).
    """

    findings: list[dict[str, Any]] = []

    def _refute(
        rule: str, tx_id: Any, op_id: Any, tx_type: Any = None, tx_state: Any = None
    ) -> None:
        findings.append(
            {
                "kind": "tx_operation_correspondence",
                "rule": rule,
                "tx_id": tx_id,
                "tx_type": tx_type,
                "tx_state": tx_state,
                "operation_id": None if op_id is None else str(op_id),
            }
        )

    transactions = Transaction.__table__
    tx, ops, here = transactions.c, debt_operations.c, _here(equivalent_id)
    names_it = tx.payload["equivalent"].as_string()
    statement = (
        select(
            tx.tx_id,
            tx.type,
            tx.state,
            ops.id.label("op_id"),
            ops.kind.label("op_kind"),
            here.label("op_here"),
        )
        .select_from(transactions.outerjoin(debt_operations, ops.tx_id == tx.tx_id))
        .where(
            or_(
                names_it == str(equivalent_id),
                names_it
                == select(Equivalent.code)
                .where(Equivalent.id == equivalent_id)
                .scalar_subquery(),
                here,
            )
        )
    )
    pairs = read = 0
    async with aclosing(_streamed(session, statement)) as rows:
        async for row in rows:
            read += 1
            committed = row.type in _TX_KINDS and row.state == "COMMITTED"
            if committed and row.op_kind == row.type and row.op_here:
                pairs += 1
            elif committed:
                _refute(
                    "committed_transaction_without_its_operation",
                    row.tx_id,
                    row.op_id,
                    row.type,
                    row.state,
                )
            elif row.op_id is not None:
                _refute(
                    "operation_without_its_committed_transaction",
                    row.tx_id,
                    row.op_id,
                    row.type,
                    row.state,
                )
            elif not (row.type == "PAYMENT" and row.state == "ABORTED"):
                _refute(
                    "transaction_in_a_shape_no_writer_leaves",
                    row.tx_id,
                    None,
                    row.type,
                    row.state,
                )
    # The FK is RESTRICT, so a missing row is a write with the constraints off. A NULL `tx_id` meets no row.
    unmet = (
        select(ops.id, ops.tx_id)
        .where(here, ops.kind.in_(_TX_KINDS), ~exists().where(tx.tx_id == ops.tx_id))
        .order_by(ops.id)
    )
    async with aclosing(_streamed(session, unmet)) as rows:
        async for op in rows:
            _refute("operation_without_its_committed_transaction", op.tx_id, op.id)
    return findings, read, pairs


async def _structure(session: Any, equivalent_id: uuid.UUID) -> list[dict[str, Any]]:
    """030 `F-030-20` (`T3000` B): a counter-debt, a debt without a live line - states no supported writer leaves
    (a payment nets a mutual pair, `book.py::_apply_flow`; a line closes only at zero debt, `trustlines/service.py`).
    Excess over a LOWERED limit is allowed (026 В3) and returned by the checker, not raised. Any other exception
    propagates - an error of the check, never a hold."""

    checker, findings = InvariantChecker(session), []
    for check, invariant, kind, fields in (
        (
            checker.check_debt_symmetry,
            "DEBT_SYMMETRY_VIOLATION",
            "debt_counter_debt",
            ("participant_a", "participant_b"),
        ),
        (
            checker.check_trust_limits,
            "TRUST_LIMIT_VIOLATION",
            "debt_without_a_live_line",
            ("debtor_id", "creditor_id"),
        ),
    ):
        try:
            await check(equivalent_id=equivalent_id)
        except IntegrityViolationException as exc:
            if exc.details.get("invariant") != invariant:
                raise
            findings += [
                {"kind": kind, **{k: v[k] for k in fields}, "violation": v}
                for v in exc.details["violations"]
            ]
    return findings


async def verify_journal_equals_change(
    session: Any, equivalent_id: uuid.UUID
) -> ReconciliationOutcome:
    """Criteria (a) and (b), the correspondence and the structure for one equivalent: reads only, atoms."""

    sums, findings, entries_read = await _journal_sums(session, equivalent_id)

    # Criterion (b), the correspondence and the structure need no baseline: each contradiction is
    # conclusive on its own, like a row that contradicts its own arithmetic.
    b_findings, coverage = await _streamed_criterion_b(session, equivalent_id)
    findings.extend(b_findings)
    correspondence, transactions_read, pairs = await _correspondence(
        session, equivalent_id
    )
    findings.extend(correspondence)
    findings.extend(await _structure(session, equivalent_id))
    seen = {"transactions_read": transactions_read, "transaction_pairs": pairs}

    if not await _has_baseline(session, equivalent_id):
        # Without a baseline the edge predicate has nothing to be compared against. A row that
        # contradicts its own arithmetic is still conclusive, and still makes the result FAILED.
        return ReconciliationOutcome(
            equivalent_id=equivalent_id,
            findings=tuple(findings),
            missing_evidence=("baseline",),
            edges_checked=0,
            entries_read=entries_read,
            criterion_b_coverage=coverage,
            **seen,
        )

    debts = await _current_debts(session, equivalent_id)
    offset_columns = debt_reconciliation_baseline_offsets.c
    offsets: dict[Edge, int] = {
        (debtor_id, creditor_id): _atoms(amount, what="offset_amount")
        for debtor_id, creditor_id, amount in (
            await session.execute(
                select(
                    offset_columns.debtor_id,
                    offset_columns.creditor_id,
                    offset_columns.offset_amount,
                ).where(offset_columns.equivalent_id == equivalent_id)
            )
        ).all()
    }

    edges = set(debts) | set(sums) | set(offsets)
    for edge in sorted(edges, key=_edge_key):
        debt = debts.get(edge, 0)
        journal = sums.get(edge, 0)
        offset = offsets.get(edge, 0)
        if debt - journal != offset:
            findings.append(
                {
                    "kind": "edge_residual",
                    "debtor_id": str(edge[0]),
                    "creditor_id": str(edge[1]),
                    "current_debt": _money_text(debt),
                    "journal_delta_sum": _money_text(journal),
                    "baseline_offset": _money_text(offset),
                    "unexplained": _money_text(debt - journal - offset),
                }
            )

    return ReconciliationOutcome(
        equivalent_id=equivalent_id,
        findings=tuple(findings),
        missing_evidence=(),
        edges_checked=len(edges),
        entries_read=entries_read,
        criterion_b_coverage=coverage,
        **seen,
    )


async def record_outcome(session: Any, outcome: ReconciliationOutcome) -> str:
    """Persist a TRANSITION, not an observation. Does not commit. Returns `inserted` or `unchanged`.

    The latest row is read and written in the caller's one transaction: an identical fingerprint only
    advances its `last_checked_at`; anything else clears its `is_latest` and inserts the new verdict.

    CONCURRENCY, AND THE ONE CASE LEFT OPEN ON PURPOSE (coordinator decision, 2026-09-14). A run that
    read an older snapshot could, in principle, publish its verdict after a newer run published one.
    That is not prevented here, and these are the measured reasons:

    * Within one process the runs are strictly sequential: `_integrity_loop` (`app/core/maintenance_jobs.py`)
      awaits the startup run and then each periodic run before scheduling the next, and it is started once
      (`_start_configured_background_tasks`). A task that dies is recorded (`_on_background_task_done` in
      `app/utils/background_jobs.py`), not restarted concurrently. The operator's `scripts/reconcile_debts.py`
      (047 `T4702`) is a second process on the same database and takes no lock: a run of it that overlaps a
      scheduled run is the case described here, accepted at a daily cadence (spec 047, decision B, item 3).
    * No launcher, compose file or Dockerfile starts more than one worker (no `--workers`,
      `WEB_CONCURRENCY` or gunicorn anywhere in them). Overlap needs two or more processes on one
      database WITHOUT Redis, which is not a configured deployment. With Redis the integrity loop's
      distributed lock serialises the runs; without it that lock is a no-op
      (`app/utils/distributed_lock.py`).
    * The damage is bounded, and the bound is the interval PLUS a run's duration, not the interval:
      `_integrity_loop` waits `INTEGRITY_CHECKPOINT_INTERVAL_SECONDS` (86400 s by default since 047; 300 s
      when this was decided) after the
      previous run COMPLETES, and the next run then takes as long as the checkpoints and this verifier
      over every equivalent take. A stale verdict is replaced when that next run publishes, because the
      persisting state recomputes a different fingerprint from the stale one and is stored as a
      transition. Since 047 `T4704` a FAILED holds when it is published, with no re-verification, so a stale FAILED
      published after a newer PASSED also holds - a false hold, released the existing way (a later PASSED, then the
      admin's clear, which re-verifies under the row lock); before, step 5c re-verified before it held.
    * THE REDIS LOCK IS NOT RENEWED. `redis_distributed_lock` sets its key once with a TTL
      (`INTEGRITY_CHECKPOINT_LOCK_TTL_SECONDS`, by default 300 s since 047 - `max(30, interval)` before -,
      `app/core/maintenance_jobs.py`) and never
      extends it, so a run longer than the TTL could overlap a second Redis-backed process. Acceptable
      for the single-worker v0.1 deployment; a renewable lease is registered as a follow-up and is not
      built here.

    The partial unique index on the latest marker keeps at most one latest row per equivalent; it does
    not order publications. No ordering token and no publication lock are built.
    """

    results = debt_reconciliation_results.c
    now = datetime.now(timezone.utc)
    fingerprint = outcome.fingerprint()
    latest = (
        await session.execute(
            select(results.id, results.fingerprint).where(
                results.equivalent_id == outcome.equivalent_id,
                results.is_latest.is_(True),
            )
        )
    ).first()

    if latest is not None and latest.fingerprint == fingerprint:
        await session.execute(
            update(debt_reconciliation_results)
            .where(results.id == latest.id)
            .values(last_checked_at=now)
        )
        return "unchanged"

    if latest is not None:
        await session.execute(
            update(debt_reconciliation_results)
            .where(results.id == latest.id)
            .values(is_latest=False)
        )
    await session.execute(
        insert(debt_reconciliation_results).values(
            id=uuid.uuid4(),
            equivalent_id=outcome.equivalent_id,
            status=outcome.status,
            fingerprint=fingerprint,
            detail=outcome.detail(),
            checked_at=now,
            last_checked_at=now,
            is_latest=True,
        )
    )
    return "inserted"


#: 030 F-030-8: the run allowance of the freshness policy below - one run of the checkpoints and the verifier.
RESULT_RUN_ALLOWANCE = timedelta(minutes=5)
#: 030 `T3091`: how far the application's clock (`last_checked_at`) may lag the database's (a checkpoint's
#: `created_at`) before a result reads as older than the checkpoints of its own run.
RESULT_CLOCK_TOLERANCE = timedelta(seconds=60)


def result_freshness_threshold() -> timedelta:
    """How old a latest result (`last_checked_at`) may be before its equivalent stops reading healthy (030 F-030-8).

    POLICY, not a deadline: the integrity loop waits its interval AFTER a run completes, so two intervals plus one
    run. An error leaves no row and does not advance `last_checked_at`, so a lasting error shows here too.
    """

    from app.config import settings

    return (
        2
        * timedelta(seconds=int(settings.INTEGRITY_CHECKPOINT_INTERVAL_SECONDS or 300))
        + RESULT_RUN_ALLOWANCE
    )


async def open_verification_snapshot(session: Any) -> None:
    """Begin ONE read transaction for all of the verifier's reads, or refuse.

    The scheduled verifier reads journal, envelopes, baseline, debts and offsets WITHOUT the owner lock,
    so its verdict is sound only if all of its reads see one snapshot. A false FAILED is the worst outcome in this
    programme: step 5c will hold money on it.

    MEASURED 2026-09-14 by forced interleaving (a real payment committed between `_journal_sums` and
    `_current_debts`, `test_step5a_*_a_payment_committed_between_the_verifiers_reads_*`), before this
    function existed:

    * PostgreSQL, test engine at READ COMMITTED: a FALSE FAILED. Each statement took a new snapshot. The
      application engine's SERIALIZABLE would have hidden it, but that is configuration
      (`DB_POSTGRES_ISOLATION_LEVEL`), not something the verifier may lean on. So the verifier asks for
      REPEATABLE READ READ ONLY itself: one snapshot from its first read, and no write inside it.
    * SQLite: the (then four) reads DID share one snapshot (the transaction control's deferred `BEGIN` holds a
      WAL read snapshot) and the verdict computed was PASSED - but the RESULT WRITE in the same
      transaction failed with SQLITE_BUSY_SNAPSHOT ("database is locked"): a read transaction cannot
      become a write transaction after someone else committed. So the caller ends this transaction
      before it writes anything. An SQLite engine without the transaction control had no read
      transaction at all, and was refused. (History: SQLite left in programme 017, stage 3, and with
      it this function's dialect dispatch; the PostgreSQL recipe below is the one that was here.)
    """

    await session.connection(
        execution_options={
            "isolation_level": "REPEATABLE READ",
            "postgresql_readonly": True,
        }
    )


async def bound_the_waits(session: Any) -> None:
    """047 class-1 fix (2026-10-18): bound THIS transaction's lock waits and statements, so a wait fails, not hangs.

    Before it a run waited without a bound: another open transaction holding the latest result row of one
    equivalent (or its equivalent row) blocked `record_outcome` - or the reaction's hold - forever, the
    equivalents after it were never verified, and the integrity job stayed `running` while money moved.
    Now the wait ends with SQLSTATE 55P03 (`lock_timeout`) or 57014 (`statement_timeout`), which
    `run_scheduled_reconciliation` counts as an error of that equivalent ONLY - no result row, the run is not
    completed - and the next equivalent is still verified.

    `set_config(..., true)` is `SET LOCAL`: it ends with this transaction and never reaches the pool's other
    users, so the money writers' own timeouts are untouched. Called on every transaction the scheduled run
    opens: the listing, the verification snapshot (after `open_verification_snapshot`, whose isolation must be
    chosen before the first statement), the publication, and the reaction. The values and their measurements:
    `INTEGRITY_DB_LOCK_TIMEOUT_MS` and `INTEGRITY_DB_STATEMENT_TIMEOUT_MS` in `app/settings.py`.
    """

    from app.config import settings

    await session.execute(
        text(
            "SELECT set_config('lock_timeout', :lock, true), set_config('statement_timeout', :statement, true)"
        ),
        {
            # Never 0: PostgreSQL reads 0 as "no bound" - the very hang this exists against.
            "lock": f"{max(1, int(settings.INTEGRITY_DB_LOCK_TIMEOUT_MS))}ms",
            "statement": f"{max(1, int(settings.INTEGRITY_DB_STATEMENT_TIMEOUT_MS))}ms",
        },
    )


@dataclass(frozen=True)
class BaselineTaken:
    equivalent_id: uuid.UUID
    offsets_recorded: int
    edges_seen: int
    entries_read: int
    entry_arithmetic_contradictions: int


async def take_baseline(session: Any, equivalent_id: uuid.UUID) -> BaselineTaken:
    """Take THE baseline of one equivalent inside the caller's transaction.

    The caller commits; one equivalent is one transaction. Run it after seeding and before ordinary
    money operations, or - on an upgrade - as an explicit cutover on a quiet system
    (`scripts/take_reconciliation_baseline.py`). It adopts whatever the journal does not explain and
    certifies none of it.

    THE EQUIVALENT ROW `FOR UPDATE` FIRST (027 stage 2; until then one SERIALIZABLE snapshot, and before 019
    `T1909` the equivalent owner lock). Every writer of this equivalent's debts holds the row `FOR SHARE` through
    its commit - money writers via `refuse_inactive_equivalents`, a SEED or test fixture in `Book`'s completion -
    so the lock waits for each in flight and keeps new ones out until this commits: the journal sums and the
    debts below, read at READ COMMITTED after the lock, see every operation wholly or not at all, and a SEED
    either precedes the baseline (and is in it) or reads it and is refused. Taking the baseline on a live system
    is still not the documented procedure - the cutover is on a quiet system.
    """

    # `FOR NO KEY UPDATE`: it conflicts with the writers' `FOR SHARE`, not with the `FOR KEY SHARE` a debt
    # INSERT's foreign key takes - a SEED still flushing is not waited for, and refused at its completion.
    await session.execute(
        select(Equivalent.id)
        .where(Equivalent.id == equivalent_id)
        .with_for_update(key_share=True)
    )

    if await _has_baseline(session, equivalent_id):
        raise BaselineAlreadyTaken(
            f"equivalent {equivalent_id} already has a reconciliation baseline; there is exactly one "
            f"per equivalent and nothing re-baselines"
        )

    sums, contradictions, entries_read = await _journal_sums(session, equivalent_id)
    debts = await _current_debts(session, equivalent_id)
    edges = set(debts) | set(sums)
    offsets = {
        edge: debts.get(edge, 0) - sums.get(edge, 0)
        for edge in sorted(edges, key=_edge_key)
        if debts.get(edge, 0) - sums.get(edge, 0) != 0
    }

    await session.execute(
        insert(debt_reconciliation_baselines).values(
            equivalent_id=equivalent_id, taken_at=datetime.now(timezone.utc)
        )
    )
    if offsets:
        await session.execute(
            insert(debt_reconciliation_baseline_offsets),
            [
                {
                    "equivalent_id": equivalent_id,
                    "debtor_id": debtor_id,
                    "creditor_id": creditor_id,
                    "offset_amount": Decimal(atoms).scaleb(-_ATOM_EXPONENT),
                }
                for (debtor_id, creditor_id), atoms in offsets.items()
            ],
        )

    return BaselineTaken(
        equivalent_id=equivalent_id,
        offsets_recorded=len(offsets),
        edges_seen=len(edges),
        entries_read=entries_read,
        entry_arithmetic_contradictions=len(contradictions),
    )


# ==================================================================================================
# Step 5c: the reaction to a FAILED (`T1516`) - the integrity hold (`T1546`); FAIL-CLOSED since 047 `T4704`
# ==================================================================================================

#: What one reaction did. `held` is the only decision that changed state.
HOLD_SET = "set"
HOLD_ALREADY_HELD = "already_held"
#: Since 047 `T4704` (fail-closed) there is no confirmation re-run: this decision now means "the latest result is not
#: FAILED when the hold is about to be set - nothing to hold". The value is kept: it is a counter key
#: (`hold_not_confirmed`) that the logs and the operator's command read.
HOLD_NOT_CONFIRMED = "not_confirmed"
HOLD_EQUIVALENT_GONE = "equivalent_gone"

#: `RECOVERY_EVENTS_TOTAL{event=...}` of the hold. An existing counter, not a new metric.
HOLD_METRIC_EVENT = "debt_reconciliation_integrity_hold"


@dataclass(frozen=True)
class HoldDecision:
    decision: str
    result_id: uuid.UUID | None = None
    #: `findings_total` of the result row the hold points at, for the announcement; set with `HOLD_SET`.
    findings_total: int | None = None


async def _lock_the_hold(session: Any, equivalent_id: uuid.UUID) -> Any:
    """The equivalent row `FOR NO KEY UPDATE`, read for its hold: every hold decision is taken under this lock.

    WHAT BINDS THE HOLD: every money writer - payment, tick, inject, clearing in every attempt - reads the equivalent
    row `FOR SHARE` through its commit. This lock conflicts with it, so it waits for a writer that already read "not
    held" to commit, and a writer reading after this transaction committed reads the committed hold and refuses (READ
    COMMITTED, 027 stage 2). It also serialises two runners deciding the same hold (the scheduled loop and the
    operator's `scripts/reconcile_debts.py`, which takes no Redis lock): the second reads the first's committed hold.
    And it is taken BEFORE the result row is touched - the order of the admin's clear (`clear_integrity_hold`: the
    equivalent, then its latest result), so a FAILED publication (which takes this lock first) and a clear cannot
    deadlock. A publication that is not FAILED takes no lock here and keeps its old exposure: its new row's foreign
    key may wait on a clear's equivalent lock while the clear waits on the old latest row - PostgreSQL ends that with
    40P01 on one side; no money is involved. Bounded by `bound_the_waits`.
    Returns the row `(integrity_hold_result_id,)`, or None when the equivalent is gone.
    """

    return (
        await session.execute(
            select(Equivalent.integrity_hold_result_id)
            .where(Equivalent.id == equivalent_id)
            .with_for_update(key_share=True)
        )
    ).first()


async def _set_integrity_hold(
    session: Any, equivalent_id: uuid.UUID, result_id: uuid.UUID
) -> None:
    """The hold itself: one UPDATE of the equivalent row, only while it is not held already."""

    await session.execute(
        update(Equivalent)
        .where(
            Equivalent.id == equivalent_id,
            Equivalent.integrity_hold_result_id.is_(None),
        )
        .values(integrity_hold_result_id=result_id)
    )


def _findings_total(detail: Any) -> int:
    if not isinstance(detail, dict):
        detail = json.loads(detail or "{}")
    return int(detail.get("findings_total") or 0)


async def _hold_latest_failed(
    session: Any, equivalent_id: uuid.UUID, locked: Any
) -> HoldDecision:
    """Under `_lock_the_hold` (`locked` is what it returned): point the hold at the latest result row - only if that row
    is FAILED. NO VERIFICATION HERE (047 `T4704`, fail-closed): a published FAILED holds.

    IDEMPOTENT: an equivalent already held is not re-pointed or re-announced. The latest row is read `FOR SHARE` (as the
    admin's clear reads it): a concurrent publication cannot clear its latest marker before this commits, and one that
    did so first is seen (READ COMMITTED re-checks the row), so the hold never points at a row that is not the latest
    FAILED at commit.
    """

    if locked is None:
        return HoldDecision(HOLD_EQUIVALENT_GONE)
    if locked[0] is not None:
        return HoldDecision(HOLD_ALREADY_HELD, result_id=locked[0])
    results = debt_reconciliation_results.c
    latest = (
        await session.execute(
            select(results.id, results.status, results.detail)
            .where(results.equivalent_id == equivalent_id, results.is_latest.is_(True))
            .with_for_update(read=True)
        )
    ).first()
    if latest is None or latest.status != FAILED:
        return HoldDecision(HOLD_NOT_CONFIRMED)
    await _set_integrity_hold(session, equivalent_id, latest.id)
    return HoldDecision(
        HOLD_SET, result_id=latest.id, findings_total=_findings_total(latest.detail)
    )


def _announce_hold(equivalent_id: uuid.UUID, decision: HoldDecision) -> None:
    """The structured log and the metric. Called ONLY after the hold's transaction has committed."""

    logger.error(
        "debt_reconciliation.integrity_hold_set equivalent_id=%s result_id=%s findings_total=%d",
        equivalent_id,
        decision.result_id,
        decision.findings_total or 0,
    )
    try:
        from app.utils.metrics import RECOVERY_EVENTS_TOTAL

        RECOVERY_EVENTS_TOTAL.labels(event=HOLD_METRIC_EVENT, result=HOLD_SET).inc()
    except (
        Exception
    ):  # noqa: BLE001 - a metric must not turn a committed hold into an error
        logger.debug("debt_reconciliation.integrity_hold_metric_failed", exc_info=True)


async def _publish(
    session_factory: Callable[[], Any], outcome: ReconciliationOutcome
) -> tuple[str, HoldDecision | None]:
    """The publication of one verdict - and, for a FAILED, its hold - in ONE transaction (047 `T4704`, fail-closed).

    For a FAILED the equivalent row is locked first (`_lock_the_hold`), then `record_outcome` writes the evidence and
    `_hold_latest_failed` points the hold at it; one commit, or neither. Only then the log and the metric. Any
    exception propagates; the caller records it. A verdict that is not FAILED is published exactly as before.
    """

    decision = None
    async with session_factory() as session:
        await bound_the_waits(session)
        failed = outcome.status == FAILED
        locked = (
            await _lock_the_hold(session, outcome.equivalent_id) if failed else None
        )
        stored = await record_outcome(session, outcome)
        if failed:
            decision = await _hold_latest_failed(session, outcome.equivalent_id, locked)
        await session.commit()
    if decision is not None and decision.decision == HOLD_SET:
        _announce_hold(outcome.equivalent_id, decision)
    return stored, decision


async def react_to_failed(
    session_factory: Callable[[], Any], equivalent_id: uuid.UUID
) -> HoldDecision:
    """Hold an equivalent whose latest STORED result is FAILED - WITHOUT a verification pass (047 `T4704`, fail-closed).

    A fresh transaction for this equivalent alone (a hold that fails to commit cannot roll back a neighbour's), the
    equivalent row locked (`_lock_the_hold`), the hold pointed at the latest row if it is FAILED
    (`_hold_latest_failed`), COMMIT, and only then the log and the metric (emitted before the commit they would report a
    hold that rolled back). Any exception propagates to the caller, which records it as an error of this reaction.

    HISTORY. Until 047 `T4704` (2026-10-19) this re-ran the FULL verifier in its own REPEATABLE READ snapshot as the
    confirmation and held only if the re-run was FAILED too. Under one attempt deadline that was a second full pass,
    and a deadline shorter than the passes the attempt needed cut the confirmation every time, leaving the FAILED unheld
    while money moved (spec 047, `T4704`). The confirmation is removed by the advisor's stop condition: a published
    FAILED holds. Its cost - a hold on an equivalent repaired after its FAILED was published (possible only after a
    change to the database around the application) - is released the existing way: a later PASSED (the next run, or
    `scripts/reconcile_debts.py`) and the admin's clear, which re-verifies under the row lock.

    KNOWN EDGE, recorded and not built (step 5c review): a cancellation during the `commit()` can leave its outcome
    ambiguous - the hold may be durable while the log and metric are never emitted, and later runs then return
    `already_held` without announcing it; no money moves and no false hold results from it.
    """

    async with session_factory() as work:
        await bound_the_waits(work)
        locked = await _lock_the_hold(work, equivalent_id)
        decision = await _hold_latest_failed(work, equivalent_id, locked)
        if decision.decision == HOLD_SET:
            await work.commit()
        else:
            await work.rollback()

    if decision.decision == HOLD_SET:
        _announce_hold(equivalent_id, decision)
    return decision


async def _stored_failed_unheld(
    session_factory: Callable[[], Any], equivalent_id: uuid.UUID
) -> bool:
    """047 `T4704`: is the latest stored result of this equivalent `FAILED` while the equivalent is not held?

    The same two reads the code makes elsewhere - the hold column, the latest result row - in one short transaction of
    their own, bounded like every other, without locks. It only ROUTES: `react_to_failed` re-reads both under the
    equivalent's row lock and holds only if the latest row is still FAILED and the equivalent still unheld; otherwise
    the ordinary path follows. A missing equivalent row is `False` (ordinary path).
    """

    results = debt_reconciliation_results.c
    async with session_factory() as session:
        await bound_the_waits(session)
        hold = (
            await session.execute(
                select(Equivalent.integrity_hold_result_id).where(
                    Equivalent.id == equivalent_id
                )
            )
        ).first()
        latest = (
            await session.execute(
                select(results.status).where(
                    results.equivalent_id == equivalent_id, results.is_latest.is_(True)
                )
            )
        ).first()
        await session.rollback()
    return (
        hold is not None
        and hold[0] is None
        and latest is not None
        and latest.status == FAILED
    )


async def run_scheduled_reconciliation(
    session_factory: Callable[[], Any],
    *,
    equivalent_ids: Iterable[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """Verify every equivalent in its own fresh session and transaction, persisting each result.

    Called from the scheduled integrity loop, after the checkpoints have committed
    (`_run_debt_reconciliation_once` in `app/core/maintenance_jobs.py`), and - since 047 `T4702` - by the operator's
    `scripts/reconcile_debts.py`, one equivalent per call, without the checkpoints. Inactive equivalents are verified too:
    reading is not moving money, and a held equivalent keeps being verified - a later `PASSED` is what permits an admin to clear it.

    A failure while verifying ONE equivalent is logged as an error and leaves NO result row for it -
    an error is not `UNVERIFIABLE` and nothing is substituted for it - and the next equivalent is still
    verified, because they share no state. Listing the equivalents is not caught: without the list
    there is nothing to verify, and the caller logs it.

    STEP 5c, FAIL-CLOSED SINCE 047 `T4704` (2026-10-19, the advisor's stop condition). A `FAILED` - and only a `FAILED`;
    never `UNVERIFIABLE`, never an error - is published AND holds the equivalent in ONE transaction (`_publish`), with no
    confirmation re-run: one verification pass per equivalent. An equivalent whose latest STORED result is already
    `FAILED` and which is not held (a run cut before its hold committed, or a hold that failed) is held first, WITHOUT a
    verification pass (`react_to_failed`), and is verified by the next run. A FAILED whose publication-and-hold
    transaction fails counts as a `FAILED` verdict of this run and a `hold_errors` (neither the evidence nor the hold
    stands); a stored FAILED whose hold fails counts as `hold_errors` alone. Neither stops the loop; the next run reacts
    again.
    """

    if equivalent_ids is None:
        async with session_factory() as session:
            await bound_the_waits(session)
            equivalent_ids = (
                (await session.execute(select(Equivalent.id).order_by(Equivalent.code)))
                .scalars()
                .all()
            )

    counts = {
        PASSED: 0,
        FAILED: 0,
        UNVERIFIABLE: 0,
        "error": 0,
        "rows_inserted": 0,
        "rows_unchanged": 0,
        f"hold_{HOLD_SET}": 0,
        f"hold_{HOLD_ALREADY_HELD}": 0,
        f"hold_{HOLD_NOT_CONFIRMED}": 0,
        f"hold_{HOLD_EQUIVALENT_GONE}": 0,
        "hold_errors": 0,
        "errored_equivalents": [],
    }

    def _erred(equivalent_id: uuid.UUID, error: Exception) -> None:
        # 047: a lock wait or a statement past its bound (55P03 / 57014, `bound_the_waits`) lands here too - an
        # error of THIS equivalent only; the next one is still verified, so one held row hides no other's verdict.
        counts["error"] += 1
        counts["errored_equivalents"].append(
            str(equivalent_id)
        )  # 030 T3091: whose verdict is unknown
        logger.exception(
            "debt_reconciliation.error equivalent_id=%s sqlstate=%s",
            equivalent_id,
            sqlstate(error),
        )

    def _hold_erred(equivalent_id: uuid.UUID, error: Exception) -> None:
        counts["hold_errors"] += 1
        counts["errored_equivalents"].append(str(equivalent_id))
        logger.exception(
            "debt_reconciliation.integrity_hold_error equivalent_id=%s sqlstate=%s",
            equivalent_id,
            sqlstate(error),
        )

    for equivalent_id in list(equivalent_ids):
        # 047 `T4704`: a STORED FAILED that holds nothing yet is held first, with no verification pass - so a deadline
        # spent on equivalents before it (or on its own pass) can no longer leave it unheld while money moves.
        try:
            stored_failed_unheld = await _stored_failed_unheld(
                session_factory, equivalent_id
            )
        except (
            Exception
        ) as error:  # noqa: BLE001 - classified: an error of this equivalent, as below
            _erred(equivalent_id, error)
            continue
        if stored_failed_unheld:
            try:
                decision = await react_to_failed(session_factory, equivalent_id)
            except (
                Exception
            ) as error:  # noqa: BLE001 - classified: an error of this reaction only; the loop goes on
                _hold_erred(equivalent_id, error)
                continue
            if decision.decision == HOLD_SET:
                counts[
                    f"hold_{HOLD_SET}"
                ] += 1  # no verdict: nothing was verified; the next run verifies it
                continue
            # Not held by this call (held meanwhile by another runner, gone, or the latest is no longer FAILED): the
            # equivalent takes the ordinary path below; the empty reaction is not counted.
        try:
            # ONE snapshot for every verification read, ended before anything is written.
            async with session_factory() as session:
                await open_verification_snapshot(session)
                await bound_the_waits(session)
                outcome = await verify_journal_equals_change(session, equivalent_id)
                await session.rollback()
        except (
            Exception
        ) as error:  # noqa: BLE001 - classified: an error, recorded as one, no result substituted
            _erred(equivalent_id, error)
            continue
        try:
            # The latest-row read and the write - and for a FAILED the hold - in one transaction of their own.
            stored, decision = await _publish(session_factory, outcome)
        except (
            Exception
        ) as error:  # noqa: BLE001 - classified below; no result substituted
            if outcome.status == FAILED:
                # This run's verdict is FAILED; its evidence and its hold were one transaction and neither stands.
                counts[FAILED] += 1
                _hold_erred(equivalent_id, error)
            else:
                _erred(equivalent_id, error)
            continue
        counts[outcome.status] += 1
        counts[f"rows_{stored}"] += 1
        if decision is not None:
            counts[f"hold_{decision.decision}"] += 1

    logger.info(
        "debt_reconciliation.completed passed=%d failed=%d unverifiable=%d errors=%d "
        "rows_inserted=%d rows_unchanged=%d holds_set=%d hold_errors=%d",
        counts[PASSED],
        counts[FAILED],
        counts[UNVERIFIABLE],
        counts["error"],
        counts["rows_inserted"],
        counts["rows_unchanged"],
        counts[f"hold_{HOLD_SET}"],
        counts["hold_errors"],
    )
    return counts
