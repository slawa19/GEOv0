"""064 F5: the route limits a payment searches with and the result it returns, written down by hand."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.core.payments.service import _committed_result, _route_limits
from app.schemas.payment import PaymentConstraints

#: The hub's settings in every case: 6 hops, 3 paths, 500 ms.
_CASES = {  # client constraints, multipath flag -> max_hops, max_paths, timeout_ms, avoid
    "no constraints": (None, True, (6, 3, 500, None)),
    "client below the hub": ({"max_hops": 2, "max_paths": 2, "timeout_ms": 100}, True, (2, 2, 100, None)),
    "client above the hub": ({"max_hops": 10, "max_paths": 10, "timeout_ms": 120_000}, True, (6, 3, 500, None)),
    "multipath off": (None, False, (6, 1, 500, None)),
    "multipath off, client asks for more": ({"max_paths": 2}, False, (6, 1, 500, None)),
    "avoid": ({"avoid": ["pid-c", "pid-b"]}, True, (6, 3, 500, ["pid-c", "pid-b"])),
}


@pytest.mark.parametrize(("constraints", "multipath_enabled", "expected"), _CASES.values(), ids=_CASES.keys())
def test_the_client_may_only_lower_the_hubs_limits(constraints, multipath_enabled, expected):
    limits = _route_limits(
        PaymentConstraints(**constraints) if constraints is not None else None,
        multipath_enabled=multipath_enabled,
        server_max_hops=6,
        server_max_paths=3,
        server_timeout_ms=500,
    )

    assert (limits.max_hops, limits.max_paths, limits.timeout_ms, limits.avoid) == expected


def test_the_result_of_a_committed_payment_is_exactly_this():
    result = _committed_result(
        "tx-1",
        sender_pid="pid-a",
        receiver_pid="pid-d",
        equivalent_code="UAH",
        amount=Decimal("6.00"),
        routes_found=[(["pid-a", "pid-c", "pid-d"], Decimal("4.00")), (["pid-a", "pid-b", "pid-d"], Decimal("2.00"))],
        tx_row=(
            "COMMITTED",
            datetime(2027, 1, 2, 10, 0, 0, tzinfo=timezone.utc),
            datetime(2027, 1, 2, 10, 0, 1, tzinfo=timezone.utc),
        ),
    )

    assert result.model_dump_json(by_alias=True) == (
        '{"tx_id":"tx-1","status":"COMMITTED","from":"pid-a","to":"pid-d","equivalent":"UAH","amount":"6.00",'
        '"routes":[{"path":["pid-a","pid-c","pid-d"],"amount":"4.00"},'
        '{"path":["pid-a","pid-b","pid-d"],"amount":"2.00"}],'
        '"error":null,"created_at":"2027-01-02T10:00:00Z","committed_at":"2027-01-02T10:00:01Z"}'
    )
