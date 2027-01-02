"""064 T6403 (F2): one evaluation of the invariants, two answer forms.

`POST /integrity/verify` ran every check twice per equivalent - for its answer, and again inside the checkpoint it
computes for the checksum - and dropped the second verdict. The severity was decided in two places
(`app/core/integrity.py` and `app/api/v1/integrity.py`). Now `evaluate_invariants` decides it once, and the
checkpoint, `verify`, `status` and the audit row are forms of that verdict.

The forms DIFFER, and the difference is held here: a checkpoint names its alerts by check (`trust_limits`) and has no
`value`/`details` on a passed symmetry check; the API spells an alert out with the code and the count and answers both
keys as null. `status` adds the alerts of the stored reconciliation, which `verify` does not.

Not seen here: the order of the SQL, and the answers under a hold or a stored reconciliation result
(`test_p024_integrity_status_sees_hold_postgres.py`).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.config import settings
from app.core.integrity import compute_integrity_checkpoint_for_equivalent
from app.core.invariants import InvariantChecker
from app.db.models.audit_log import IntegrityAuditLog
from app.db.models.debt import Debt
from app.db.models.equivalent import Equivalent
from app.db.models.participant import Participant
from app.db.models.trustline import TrustLine
from tests.debt_setup import debt_fixture_setup

ADMIN = {"X-Admin-Token": settings.ADMIN_TOKEN}
ZERO_SUM = {"status": "not_verified", "reason": "check_withdrawn"}
GROWTH = {"status": "not_verified", "reason": "requires_operation_prestate"}


async def _book(db_session, state: str):
    """Debt a -> b of 5 on a live line of 100; `limit`: no line at all; `symmetry`: a counter-debt b -> a of 3."""

    n = uuid.uuid4().hex[:10]
    eq = Equivalent(code=("T" + n).upper(), symbol="T", description=None, precision=2, metadata_={}, is_active=True)
    # A fixed order of the two ids: the symmetry check reports a pair once, the smaller id first.
    low, high = sorted((uuid.uuid4(), uuid.uuid4()))
    a = Participant(id=low, pid="A" + n, display_name="A", public_key="pkA-" + n)
    b = Participant(id=high, pid="B" + n, display_name="B", public_key="pkB-" + n)
    db_session.add_all([eq, a, b])
    await db_session.flush()

    def line(creditor, debtor):
        return TrustLine(
            from_participant_id=creditor.id,
            to_participant_id=debtor.id,
            equivalent_id=eq.id,
            limit=Decimal("100"),
            status="active",
            policy={"auto_clearing": True},
        )

    rows = [Debt(debtor_id=a.id, creditor_id=b.id, equivalent_id=eq.id, amount=Decimal("5"))]
    if state != "limit":
        rows.append(line(b, a))
    if state == "symmetry":
        rows += [Debt(debtor_id=b.id, creditor_id=a.id, equivalent_id=eq.id, amount=Decimal("3")), line(a, b)]
    async with debt_fixture_setup(db_session, label="setup"):
        db_session.add_all(rows)
    await db_session.commit()
    return eq, a, b


@pytest.mark.asyncio
async def test_verify_runs_each_check_once_per_equivalent(client, db_session, monkeypatch):
    first, _, _ = await _book(db_session, "healthy")
    second, _, _ = await _book(db_session, "limit")

    calls: list[tuple[str, uuid.UUID]] = []

    def counted(name, check):
        async def run(self, *args, **kwargs):
            calls.append((name, kwargs["equivalent_id"]))
            return await check(self, *args, **kwargs)

        return run

    for name in [n for n in vars(InvariantChecker) if n.startswith("check_")]:
        monkeypatch.setattr(InvariantChecker, name, counted(name, getattr(InvariantChecker, name)))

    response = await client.post("/api/v1/integrity/verify", json={}, headers=ADMIN)
    assert response.status_code == 200, response.text
    answered = response.json()["equivalents"]
    assert first.code in answered and second.code in answered, sorted(answered)

    calls = [call for call in calls if call[1] in (first.id, second.id)]
    expected = [(name, eq.id) for eq in (first, second) for name in ("check_trust_limits", "check_debt_symmetry")]
    assert sorted(calls) == sorted(expected), f"actual={len(calls)} check calls, expected={len(expected)}: {calls}"


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["healthy", "limit", "symmetry"])
async def test_one_verdict_keeps_every_answer_form(client, db_session, state):
    eq, a, b = await _book(db_session, state)
    ids = {"debtor_id": str(a.id), "creditor_id": str(b.id), "equivalent_id": str(eq.id)}

    trust = {"passed": True, "violations": 0, "over_limit_allowed": [], "growth": GROWTH}
    symmetry = {"passed": True, "violations": 0}
    severity, names, texts = "healthy", [], []
    if state == "limit":
        item = {**ids, "debt_amount": "5.00000000", "trust_limit": "0", "violation_amount": "5.00000000"}
        details = {"invariant": "TRUST_LIMIT_VIOLATION", "violations": [item]}
        trust.update(passed=False, violations=1, details=details)
        severity, names, texts = "critical", ["trust_limits"], [f"Trust limit violations in {eq.code}: 1"]
    if state == "symmetry":
        item = {
            "participant_a": str(a.id),
            "participant_b": str(b.id),
            "equivalent_id": str(eq.id),
            "debt_a_to_b": "5.00000000",
            "debt_b_to_a": "3.00000000",
            "net_debt": "2.00000000",
        }
        details = {"invariant": "DEBT_SYMMETRY_VIOLATION", "violations": [item]}
        symmetry.update(passed=False, violations=1, details=details)
        severity, names, texts = "warning", ["debt_symmetry"], [f"Debt symmetry violations in {eq.code}: 1"]

    # The checkpoint form.
    checkpoint = await compute_integrity_checkpoint_for_equivalent(db_session, equivalent_id=eq.id)
    stored = dict(checkpoint.invariants_status)
    stored.pop("computed_at")
    assert stored == {
        "debts_count": 2 if state == "symmetry" else 1,
        "trustlines_count": {"healthy": 1, "limit": 0, "symmetry": 2}[state],
        "debts_non_negative": True,
        "debts_negative_count": 0,
        "status": severity,
        "checks": {"zero_sum": ZERO_SUM, "trust_limits": trust, "debt_symmetry": symmetry},
        "alerts": names,
        "passed": severity == "healthy",
        "unverified": ["zero_sum"],
    }

    # The API form, the same in `verify` and in `status`.
    invariants = {
        "zero_sum": ZERO_SUM,
        "trust_limits": {"details": None, **trust},
        "debt_symmetry": {"value": None, "details": None, **symmetry},
    }
    response = await client.post("/api/v1/integrity/verify", json={"equivalent": eq.code}, headers=ADMIN)
    assert response.status_code == 200, response.text
    verify = response.json()
    entry = {"checksum": "", "last_verified": None, "invariants": invariants, "unverified": ["zero_sum"]}
    assert verify["equivalents"] == {eq.code: {"status": severity, **entry}}
    assert (verify["status"], verify["alerts"]) == (severity, texts)

    response = await client.get("/api/v1/integrity/status", headers=ADMIN)
    assert response.status_code == 200, response.text
    status = response.json()
    # No stored reconciliation result: `status` is at least a warning and says why.
    with_reconciliation = "warning" if severity == "healthy" else severity
    assert status["equivalents"][eq.code] == {"status": with_reconciliation, **entry}
    assert [alert for alert in status["alerts"] if eq.code in alert] == texts + [f"Debt reconciliation result missing for {eq.code}"]

    # The audit row of the verify.
    (row,) = (
        (await db_session.execute(select(IntegrityAuditLog).where(IntegrityAuditLog.equivalent_code == eq.code)))
        .scalars()
        .all()
    )
    assert (row.operation_type, row.equivalent_code, row.tx_id) == ("INTEGRITY_VERIFY", eq.code, None)
    assert row.state_checksum_before == row.state_checksum_after == checkpoint.checksum
    assert row.affected_participants == {}
    assert row.invariants_checked == invariants
    assert row.verification_passed is (severity == "healthy")
    assert row.error_details == (
        None
        if severity == "healthy"
        else {"status": severity, "checked_at": row.error_details["checked_at"], "invariants": invariants}
    )
