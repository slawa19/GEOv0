"""064 F5: the exact JSON a clearing records - key order, edge order, amount strings - written down by hand."""

import json
import uuid
from decimal import Decimal

from app.core.clearing.service import ClearingOccurrence, _clearing_payload_and_intent
from app.db.models.debt import Debt
from app.db.models.equivalent import Equivalent

EQ, PLAN = uuid.UUID(int=0xE0), uuid.UUID(int=0xF0)
A, B, C = uuid.UUID(int=0xA), uuid.UUID(int=0xB), uuid.UUID(int=0xC)
D1, D2, D3 = uuid.UUID(int=1), uuid.UUID(int=2), uuid.UUID(int=3)
ZERO = "00000000-0000-0000-0000-0000000000"

_OCCURRENCE = (
    f'{{"version": 2, "plan_id": "{ZERO}f0", "equivalent_id": "{ZERO}e0", "ordinal": 4, '
    f'"debt_ids": ["{ZERO}03", "{ZERO}01", "{ZERO}02"], "amount_atoms": "250000000"}}'
)
_PAYLOAD = (
    f'{{"cycle": ["{ZERO}03", "{ZERO}01", "{ZERO}02"], "amount": "2.50", "equivalent": "UAH", "edges": ['
    f'{{"debt_id": "{ZERO}03", "debtor": "pid-a", "creditor": "pid-b", "amount": "2.50"}}, '
    f'{{"debt_id": "{ZERO}01", "debtor": "pid-b", "creditor": "pid-c", "amount": "2.50"}}, '
    f'{{"debt_id": "{ZERO}02", "debtor": "pid-c", "creditor": "pid-a", "amount": "2.50"}}], '
    f'"occurrence": {_OCCURRENCE}}}'
)
_INTENT = (
    f'{{"tx_id": "{uuid.uuid5(uuid.UUID("5f3c2e7a-0d6b-4a53-9e8f-023b00000002"), f"{PLAN}:{EQ}:4")}", '
    f'"clear_amount": "2.50000000", "equivalent_id": "{ZERO}e0", "cycle": ['
    f'{{"debt_id": "{ZERO}03", "amount": "5.00000000", "debtor_id": "{ZERO}0a", "creditor_id": "{ZERO}0b"}}, '
    f'{{"debt_id": "{ZERO}01", "amount": "7.25000000", "debtor_id": "{ZERO}0b", "creditor_id": "{ZERO}0c"}}, '
    f'{{"debt_id": "{ZERO}02", "amount": "2.50000000", "debtor_id": "{ZERO}0c", "creditor_id": "{ZERO}0a"}}], '
    f'"occurrence": {_OCCURRENCE}}}'
)


def test_the_recorded_json_is_exactly_this():
    occurrence = ClearingOccurrence(
        plan_id=PLAN, equivalent_id=EQ, ordinal=4, debt_ids=(D3, D1, D2), amount_atoms=250_000_000
    )
    debts = [
        Debt(id=debt_id, debtor_id=debtor, creditor_id=creditor, equivalent_id=EQ, amount=Decimal(amount))
        for debt_id, debtor, creditor, amount in ((D3, A, B, "5"), (D1, B, C, "7.25"), (D2, C, A, "2.5"))
    ]

    payload, intent = _clearing_payload_and_intent(
        occurrence,
        [{"debt_id": str(debt_id)} for debt_id in occurrence.debt_ids],
        debts,
        Equivalent(id=EQ, code="UAH", precision=2),
        {A: "pid-a", B: "pid-b", C: "pid-c"},
    )

    assert json.dumps(payload) == _PAYLOAD
    assert json.dumps(intent) == _INTENT
