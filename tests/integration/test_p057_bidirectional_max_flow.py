"""057: the two parties estimate the same directed payment on the current book."""

import httpx
import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.core.payments.router import PaymentRouter
from app.main import app
from tests.conftest import MODE_B
from tests.integration.test_p054_F_router_regressions import (
    _debts,
    _http_pay,
    _line,
    _world,
)

FLOW = "/api/v1/payments/max-flow"


async def _get(client, code, people, caller, source=None, target=None):
    query = {"equivalent": code}
    if source:
        query["from"] = people[source]["pid"]
    if target:
        query["to"] = people[target]["pid"]
    headers = people[caller]["headers"] if caller else {}
    return await client.get(FLOW, headers=headers, params=query)


def _estimate(response, amount):
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {
        "max_amount",
        "paths",
        "bottlenecks",
        "algorithm",
        "computed_at",
    }
    assert body["max_amount"] == amount
    return body


def _error(response, status, code):
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code
    assert error["request_id"] == response.headers["X-Request-ID"]
    return error


async def _book(client, db_session):
    code, people, factory = await _world(client, db_session, "ABC", "MF")
    await _line(client, people["B"], people["A"], code, "80.00")
    _, status, payment = await _http_pay(
        client, people["A"], people["B"], code, "12.00"
    )
    assert status == 200 and payment["status"] == "COMMITTED", payment
    assert await _debts(factory, code, people) == {"A->B": "12.00"}
    return code, people


@MODE_B
async def test_incoming_debt_offset_and_fresh_estimates(
    client, db_session, monkeypatch
):
    code, p = await _book(client, db_session)
    monkeypatch.setattr(settings, "FEATURE_FLAGS_FULL_MULTIPATH_ENABLED", True)
    for caller, source, target, direction, amount in (
        ("A", None, "B", "AB", "68.00"),
        ("B", None, "A", "BA", "12.00"),
        ("A", "B", None, "BA", "12.00"),
        ("A", "B", "A", "BA", "12.00"),
        ("A", "A", "B", "AB", "68.00"),
    ):
        body = _estimate(await _get(client, code, p, caller, source, target), amount)
        assert body["paths"] == [
            {"path": [p[n]["pid"] for n in direction], "capacity": amount}
        ]

    _, status, payment = await _http_pay(client, p["A"], p["B"], code, "3.00")
    assert status == 200 and payment["status"] == "COMMITTED", payment
    _estimate(await _get(client, code, p, "A", target="B"), "65.00")
    _estimate(await _get(client, code, p, "A", source="B"), "15.00")


@MODE_B
async def test_third_party_refused_before_graph_both_parties_allowed(
    client, db_session, monkeypatch
):
    code, p = await _book(client, db_session)
    reads = []
    original = PaymentRouter.build_graph

    async def observe(self, equivalent):
        reads.append(equivalent)
        return await original(self, equivalent)

    monkeypatch.setattr(PaymentRouter, "build_graph", observe)
    response = await _get(client, code, p, "C", "A", "B")
    assert (response.status_code, reads) == (403, []), response.text
    _error(response, 403, "E006")
    _error(await _get(client, code, p, "C", "A", "A"), 403, "E006")
    assert not reads
    for caller in "AB":
        _estimate(await _get(client, code, p, caller, "A", "B"), "68.00")
    assert reads == [code, code]


async def test_intermediary_is_private_in_both_views(client, db_session, monkeypatch):
    code, p, _ = await _world(client, db_session, "ABC", "MF")
    await _line(client, p["B"], p["A"], code, "80.00")
    await _line(client, p["C"], p["B"], code, "40.00")
    monkeypatch.setattr(settings, "FEATURE_FLAGS_FULL_MULTIPATH_ENABLED", False)
    for caller, source, target in (("A", None, "C"), ("C", "A", None)):
        body = _estimate(await _get(client, code, p, caller, source, target), "40.00")
        assert body["paths"] == body["bottlenecks"] == []


async def test_direction_required_and_self_refused_before_graph(
    client, db_session, monkeypatch
):
    code, p, _ = await _world(client, db_session, "A", "MF")

    async def unexpected(*args, **kwargs):
        pytest.fail("invalid direction reached build_graph")

    monkeypatch.setattr(PaymentRouter, "build_graph", unexpected)
    _error(await _get(client, code, p, "A"), 400, "E009")
    for source, target in (("A", None), (None, "A"), ("A", "A")):
        error = _error(await _get(client, code, p, "A", source, target), 400, "E009")
        assert error["message"] == "Cannot pay to yourself"


async def test_active_bearer_and_equivalent_required(client, db_session, admin_headers):
    code, p, _ = await _world(client, db_session, "AB", "MF")
    anonymous = await _get(client, code, p, None, source="B")
    assert anonymous.status_code == 401, anonymous.text
    assert anonymous.headers["WWW-Authenticate"] == "Bearer"
    missing = await client.get(
        FLOW, headers=p["A"]["headers"], params={"to": p["B"]["pid"]}
    )
    _error(missing, 422, "E009")
    frozen = await client.post(
        f"/api/v1/admin/participants/{p['A']['pid']}/freeze",
        headers=admin_headers,
        json={"reason": "Test inactive caller"},
    )
    assert frozen.status_code == 200, frozen.text
    _error(await _get(client, code, p, "A", source="B"), 403, "E006")


async def test_no_path_is_zero_but_graph_failure_is_not(
    client, db_session, monkeypatch
):
    code, p, _ = await _world(client, db_session, "AB", "MF")
    _estimate(await _get(client, code, p, "A", target="B"), "0.00")

    async def broken(*args, **kwargs):
        raise SQLAlchemyError("controlled graph read failure")

    with monkeypatch.context() as patch:
        patch.setattr(PaymentRouter, "build_graph", broken)
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as http:
            _error(await _get(http, code, p, "A", target="B"), 500, "E010")
    _estimate(await _get(client, code, p, "B", source="A"), "0.00")
