"""H1 API drill. Run python -m scripts.verify_independent_hubs with migrated H1_DB_A/B.

Only disposable loopback databases. HTTPS origins are signed hints, not TLS probes.
The shared creditor is a control for JWT isolation, not a wallet derivation rule.
"""

import json
import os
import secrets
import socket
import subprocess
import sys
import time
from base64 import b64decode, b64encode
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from nacl.signing import SigningKey
from sqlalchemy.engine import make_url

from app.core.auth.canonical import canonical_json, login_message_v2
from app.settings import _require_postgresql_database_url


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def b64(data):
    return b64encode(bytes(data)).decode("ascii")


def signed(key, **body):
    return dict(body, signature=b64(key.sign(canonical_json(body)).signature))


def call(client, path, auth=None, body=None, expected=200):
    response = client.request(
        "GET" if body is None else "POST", path, headers=auth, json=body
    )
    check(
        response.status_code == expected,
        f"{client.base_url}{path}: {response.status_code}, expected {expected}",
    )
    return response.json()


@contextmanager
def hub(label, port, directory):
    env_name = f"H1_DB_{label}"
    raw_url = os.environ[env_name]
    try:
        _require_postgresql_database_url(raw_url)
    except RuntimeError:
        raise RuntimeError(f"Invalid {env_name}") from None
    check(raw_url == raw_url.strip(), f"Invalid {env_name}")
    url = make_url(raw_url)
    check(
        (url.host, url.port, url.database, bool(url.query))
        == (
            "127.0.0.1",
            25461,
            "geov0_test_h61" + label.lower(),
            False,
        ),
        f"Expected disposable local H1_DB_{label}",
    )
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", port))
    root = SigningKey.generate()
    name = "h61-" + label.lower()
    now = int(time.time())
    descriptor = dict(
        domain="geo-hub-descriptor-v1",
        hub_id=name,
        revision=1,
        ledger_epoch=1,
        api_endpoints=[f"https://{name}.localhost"],
        issued_at=now,
        expires_at=now + 3600,
    )
    passport = dict(
        descriptor=descriptor,
        root_sig_b64=b64(root.sign(canonical_json(descriptor)).signature),
    )
    path = Path(directory) / f"{name}.json"
    path.write_text(json.dumps(passport), encoding="utf-8")
    env = dict(
        os.environ,
        ENV="test",
        DATABASE_URL=url.render_as_string(hide_password=False),
        REDIS_ENABLED="false",
        CLEARING_PERIODIC_ENABLED="false",
        ADMIN_DEV_MODE="false",
        JWT_SECRET=secrets.token_hex(32),
        ADMIN_TOKEN=secrets.token_hex(32),
        AUTH_ALLOW_LEGACY_RAW_CHALLENGE="false",
        HUB_ID=name,
        HUB_LEDGER_EPOCH="1",
        HUB_ROOT_PUBKEY_B64=b64(root.verify_key),
        HUB_DESCRIPTOR_PATH=str(path),
    )
    cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "app.hub_app:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--workers",
        "1",
        "--log-level",
        "warning",
    ]
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}/api/v1/", trust_env=False
    ) as client:
        proc = subprocess.Popen(cmd, env=env)
        try:
            deadline = time.monotonic() + 45
            while True:
                check(proc.poll() is None, f"{name} exited during startup")
                try:
                    info = call(client, "hub-info")
                    break
                except httpx.ConnectError:
                    check(time.monotonic() < deadline, f"{name} startup timeout")
                    time.sleep(0.1)

            def verify_info(response):
                received = response["hub_descriptor"]
                root.verify_key.verify(
                    canonical_json(received["descriptor"]),
                    b64decode(received["root_sig_b64"], validate=True),
                )
                check(
                    received == passport
                    and response["ledger_epoch"] == descriptor["ledger_epoch"]
                    and response["hub_id"] == name
                    and response["auth_v2_required"],
                    f"{name} signed discovery",
                )

            verify_info(info)
            if "UAH" not in info["active_equivalents"]:
                call(
                    client,
                    "admin/equivalents",
                    {"X-Admin-Token": env["ADMIN_TOKEN"]},
                    dict(
                        code="UAH",
                        precision=2,
                        is_active=True,
                        reason="H1 isolated test",
                    ),
                )
            yield client, name, verify_info
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def register(client, name, key, role):
    body = signed(
        key, display_name=f"H1 {role}", type="person", public_key=b64(key.verify_key)
    )
    pid = call(client, "participants", body=body, expected=201)["pid"]
    challenge = call(client, "auth/challenge", body={"pid": pid})["challenge"]
    message = login_message_v2(hub_id=name, challenge=challenge)
    login = dict(
        auth_version=2,
        pid=pid,
        challenge=challenge,
        signature=b64(key.sign(message).signature),
    )
    token = call(client, "auth/login", body=login)["access_token"]
    return pid, {"Authorization": "Bearer " + token}


def pay(client, name, creditor, amount):
    payer = SigningKey.generate()
    source, sender = register(client, name, payer, "payer")
    dest, receiver = register(client, name, creditor, "creditor")
    line = signed(creditor, to=source, equivalent="UAH", limit=str(amount + 10))
    call(client, "trustlines", receiver, line, 201)
    tx = "h1-" + secrets.token_hex(12)
    body = signed(payer, to=dest, equivalent="UAH", amount=str(amount), tx_id=tx)
    result = call(client, "payments", sender, body)
    check(result["tx_id"] == tx and result["status"] == "COMMITTED", f"{name} payment")
    return dest, receiver, tx, source


def verify(client, local, foreign, amount, verify_info):
    pid, auth, tx, source = local
    check(pid == foreign[0], "control PID mismatch")
    me = call(client, "participants/me", auth)
    balances = {
        row["equivalent"]: Decimal(row["net_balance"])
        for row in me["stats"]["per_equivalent"]
    }
    check(
        me["pid"] == pid and balances["UAH"] == amount, "wrong local creditor balance"
    )
    row = call(client, "payments/" + tx, auth)
    check(
        (
            row["tx_id"],
            row["status"],
            row["from"],
            row["to"],
            row["equivalent"],
            Decimal(row["amount"]),
        )
        == (tx, "COMMITTED", source, pid, "UAH", amount),
        "wrong local payment",
    )
    call(client, "participants/me", foreign[1], expected=401)
    call(client, "payments/" + foreign[2], auth, expected=404)
    verify_info(call(client, "hub-info"))


if __name__ == "__main__":
    work = Path(__file__).resolve().parents[1] / ".local-run"
    work.mkdir(exist_ok=True)
    with (
        TemporaryDirectory(dir=work, prefix="h1-") as tmp,
        hub("A", 25462, tmp) as (a, name_a, verify_a),
        hub("B", 25463, tmp) as (b, name_b, verify_b),
    ):
        control = SigningKey.generate()
        first = pay(a, name_a, control, 11)
        second = pay(b, name_b, control, 23)
        verify(b, second, first, 23, verify_b)
        verify(a, first, second, 11, verify_a)
        print(
            "H1 API A -> B -> A: signed passports, own balances +11/+23 UAH, foreign JWT 401, foreign tx 404"
        )
