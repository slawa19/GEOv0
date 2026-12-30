"""L1 only. Keep the JSON from ring/after private: it carries a disposable signer."""

import asyncio
import base64
import json
import secrets
import subprocess
import sys
from decimal import Decimal

import asyncpg
import httpx
from nacl.signing import SigningKey

from app.config import settings
from app.core.auth.canonical import canonical_json
from app.core.auth.crypto import get_pid_from_public_key

INTERNAL = "http://app:8000/api/v1/"
ADMIN = {"X-Admin-Token": settings.ADMIN_TOKEN}
AMOUNTS = [10, 13, 16]


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def b64(value):
    return base64.b64encode(value).decode()


def sign(key, data):
    return b64(key.sign(canonical_json(data)).signature)


async def call(client, path, body=None, headers=None, expected=200):
    response = await client.request(
        "GET" if body is None else "POST", path, json=body, headers=headers
    )
    check(
        response.status_code == expected,
        f"{path}: {response.status_code}, expected {expected}",
    )
    if "Origin" in client.headers:
        check(
            response.headers.get("access-control-allow-origin")
            in ("*", client.headers["Origin"]),
            f"CORS {path}",
        )
    return response.json()


async def seed(client):
    if "UAH" not in (await call(client, "hub-info"))["active_equivalents"]:
        await call(
            client,
            "admin/equivalents",
            dict(code="UAH", precision=2, is_active=True, reason="L1 isolated test"),
            ADMIN,
        )
    check(
        "UAH" in (await call(client, "hub-info"))["active_equivalents"], "UAH inactive"
    )


async def login(client, key, pid):
    challenge = (await call(client, "auth/challenge", {"pid": pid}))["challenge"]
    signed = dict(domain="geo-auth-v1", hub_id=settings.HUB_ID, challenge=challenge)
    result = await call(
        client,
        "auth/login",
        dict(
            auth_version=2,
            pid=pid,
            challenge=challenge,
            signature=sign(key, signed),
            device_info={"platform": "L1-Ledger-UA"},
        ),
    )
    return {"Authorization": "Bearer " + result["access_token"]}


async def payment(client, key, auth, dest, amount):
    tx = "l1-" + secrets.token_hex(12)
    body = dict(to=dest, equivalent="UAH", tx_id=tx, amount=str(amount))
    result = await call(
        client, "payments", dict(**body, signature=sign(key, body)), auth
    )
    check(
        result["status"] == "COMMITTED" and result["tx_id"] == tx,
        "payment not committed",
    )
    return tx


async def read(client, auth, tx, source, dest, amount):
    row = await call(client, "payments/" + tx, headers=auth)
    check(
        (
            row["tx_id"],
            row["status"],
            row["from"],
            row["to"],
            row["equivalent"],
            Decimal(row["amount"]),
        )
        == (tx, "COMMITTED", source, dest, "UAH", amount),
        "payment mismatch",
    )


async def ring(client):
    keys = [SigningKey.generate() for _ in AMOUNTS]
    pids, auth, payments = [], [], []
    for i, key in enumerate(keys):
        public = b64(bytes(key.verify_key))
        body = dict(display_name=f"L1 member {i}", type="person", public_key=public)
        await call(
            client,
            "participants",
            dict(**body, signature=sign(key, body)),
            expected=201,
        )
        pid = get_pid_from_public_key(public)
        pids.append(pid)
        auth.append(await login(client, key, pid))
    for i, amount in enumerate(AMOUNTS):
        j = (i + 1) % 3
        body = dict(to=pids[i], limit="100", equivalent="UAH")
        await call(
            client,
            "trustlines",
            dict(**body, signature=sign(keys[j], body)),
            auth[j],
            201,
        )
        payments.append(await payment(client, keys[i], auth[i], pids[j], amount))
    return dict(key=b64(bytes(keys[0])), pids=pids, payments=payments)


async def evidence(state, restored):
    # The periodic task may finish before the third HTTP response. Use its durable
    # journal for both snapshots, then compare to actual debts in PostgreSQL.
    db = await asyncpg.connect(
        settings.DATABASE_URL.replace("postgresql+asyncpg:", "postgresql:")
    )
    try:
        pids = state["pids"]
        check(
            await db.fetchval(
                """SELECT count(*) FROM transactions
                   WHERE tx_id=ANY($1::text[]) AND type='PAYMENT' AND state='COMMITTED'""",
                state["payments"],
            )
            == 3,
            "missing ring payment",
        )
        rows = await db.fetch(
            """
            SELECT object_id, ip_address, user_agent, after_state FROM audit_log
            WHERE action='auth.login' AND object_id=ANY($1::text[])
        """,
            pids,
        )
        check({r["object_id"] for r in rows} == set(pids), "missing auth audit")
        for r in rows:
            check(
                r["ip_address"] is None
                and r["user_agent"] is None
                and "device_info" not in (r["after_state"] or ""),
                "auth audit not private",
            )
        if restored:
            check(
                not await db.fetchval(
                    "SELECT 1 FROM transactions WHERE tx_id=$1", state["after"]
                ),
                "post-target transaction survived",
            )
        else:
            check(settings.CLEARING_PERIODIC_ENABLED, "periodic clearing disabled")
        deadline = asyncio.get_running_loop().time() + 30
        while True:
            rows = await db.fetch(
                """
                SELECT o.tx_id, a.pid AS src, b.pid AS dst, j.amount_before,
                       coalesce(j.amount_after,0) AS remaining, coalesce(d.amount,0) AS amount
                FROM debt_journal_entries j JOIN debt_operations o ON o.id=j.operation_id
                JOIN transactions t ON t.tx_id=o.tx_id
                JOIN participants a ON a.id=j.debtor_id JOIN participants b ON b.id=j.creditor_id
                JOIN equivalents e ON e.id=j.equivalent_id
                LEFT JOIN debts d ON d.debtor_id=j.debtor_id AND d.creditor_id=j.creditor_id AND d.equivalent_id=j.equivalent_id
                WHERE o.kind='CLEARING' AND t.state='COMMITTED' AND e.code='UAH'
                  AND a.pid=ANY($1::text[])
            """,
                pids,
            )
            if rows:
                break
            check(
                not restored and asyncio.get_running_loop().time() < deadline,
                "no committed periodic clearing",
            )
            await asyncio.sleep(0.25)
        txs = {r["tx_id"] for r in rows}
        check(len(rows) == 3 and len(txs) == 1, "expected one clearing of three debts")
        tx = txs.pop()
        if restored:
            check(tx == state["clearing"], "clearing transaction changed")
        state["clearing"] = tx
        edges = {(r["src"], r["dst"]): r for r in rows}
        net = dict.fromkeys(pids, 0)
        for i, amount in enumerate(AMOUNTS):
            a, b = pids[i], pids[(i + 1) % 3]
            row = edges[a, b]
            check(
                row["amount_before"] == amount
                and row["remaining"] == row["amount"] == amount - 10,
                "unexpected debt change",
            )
            net[a] -= row["amount"]
            net[b] += row["amount"]
        check(list(net.values()) == [6, -3, -3], "net positions changed")
        print(
            "UAH debt 39 -> 9, positions +6/-3/-3, auth audit private", file=sys.stderr
        )
    finally:
        await db.close()


async def integrity(client):
    result = await call(client, "integrity/verify", {}, ADMIN)
    check(result["status"] == "healthy", "verify not healthy")
    for name in ("trust_limits", "debt_symmetry"):
        inv = result["equivalents"]["UAH"]["invariants"][name]
        check(inv["passed"] and inv["violations"] == 0, name)
    subprocess.run([sys.executable, "scripts/reconcile_debts.py", "--all"], check=True)
    status = await call(client, "integrity/status", headers=ADMIN)
    check(
        status["status"] == status["equivalents"]["UAH"]["status"] == "healthy",
        "bad status",
    )
    rows = (await call(client, "integrity/summary", headers=ADMIN))["equivalents"]
    check(any(r["equivalent"] == "UAH" for r in rows), "missing UAH")
    check(
        all(
            r["checked_at"] and not r["hold"] and r["status"] == "healthy" for r in rows
        ),
        "bad summary",
    )


async def main(mode):
    if mode == "xlo":
        await evidence(json.load(sys.stdin), False)
        return
    if mode == "integrity":
        check(
            not settings.CLEARING_PERIODIC_ENABLED,
            "verification requires paused clearing",
        )
        async with httpx.AsyncClient(
            base_url=INTERNAL, trust_env=False, timeout=20
        ) as admin:
            await integrity(admin)
        return
    if mode in ("seed", "ring"):
        async with httpx.AsyncClient(base_url=INTERNAL, trust_env=False) as admin:
            await seed(admin)
            if mode == "seed":
                await call(admin, "admin/migrations", expected=403)
                migration = await call(admin, "admin/migrations", headers=ADMIN)
                check(
                    migration["is_up_to_date"]
                    and migration["current_revision"] == migration["head_revision"],
                    "Core does not see the migrated schema",
                )
                return
    gw = 2 if mode in ("read2", "after") else 1
    external = dict(
        base_url=f"https://gw{gw}.localhost:1846{gw}/api/v1/",
        verify="/run/l1/tls.crt",
        headers={
            "Origin": settings.CORS_PUBLIC_API_ORIGINS[0],
            "User-Agent": "L1-Ledger-UA",
        },
    )
    options = dict(base_url=INTERNAL) if mode == "verify" else external
    async with httpx.AsyncClient(**options, trust_env=False, timeout=20) as client:
        if mode == "ring":
            state = await ring(client)
            await evidence(state, False)
        else:
            state = json.load(sys.stdin)
            key = SigningKey(base64.b64decode(state["key"]))
            a, b, c = state["pids"]
            auth = await login(client, key, a)
            if mode == "after":
                state["after"] = await payment(client, key, auth, b, 1)
                await read(client, auth, state["after"], a, b, 1)
            elif mode == "cross":
                await read(client, auth, state["after"], a, b, 1)
                print("gw2 write confirmed via gw1")
                return
            elif mode in ("read1", "read2"):
                await read(client, auth, state["payments"][0], a, b, 10)
                print(mode, "committed payment confirmed")
                return
            elif mode == "verify":
                await call(
                    client, "payments/" + state["after"], headers=auth, expected=404
                )
                await read(client, auth, state["payments"][0], a, b, 10)
                await read(client, auth, state["payments"][2], c, a, 16)
                await evidence(state, True)
                print("PITR: pre-target committed, post-target 404, journal matches")
                return
            else:
                raise ValueError(mode)
        print(json.dumps(state))


asyncio.run(main(sys.argv[1]))
