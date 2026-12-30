"""Generate disposable test credentials and verify the operator-signed passport."""

import base64
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

from nacl.signing import SigningKey, VerifyKey

root = Path(os.environ["L1_DIR"])
manifest = root / "connection.json"
passport = root / "descriptor.json"
env = root / ".env"
key = root / "signing-key"
hosts = ["gw1.localhost", "gw2.localhost"]
urls = [f"https://{h}:{18461+i}" for i, h in enumerate(hosts)]


def b64(data):
    return base64.b64encode(data).decode("ascii")


def canonical(data):
    # Descriptor fields are ASCII strings, integers and an array of origins.
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def init():
    origin = os.getenv("L1_ORIGIN", "https://client.test")
    if any(c in origin for c in "\r\n$#'\" "):
        raise ValueError("Expected an exact client origin")
    signing = SigningKey.generate()
    key.write_bytes(bytes(signing))
    public = b64(bytes(signing.verify_key))
    hub = "l1-" + secrets.token_hex(6)
    fields = {
        "HUB_ID": hub,
        "HUB_ROOT_PUBKEY_B64": public,
        "HUB_LEDGER_EPOCH": "1",
        "CLEARING_PERIODIC_ENABLED": "true",
        "CORS_PUBLIC_API_ORIGINS": origin,
    }
    for name in (
        "POSTGRES_PASSWORD",
        "ADMIN_TOKEN",
        "JWT_SECRET",
        "SIMULATOR_SESSION_SECRET",
    ):
        fields[name] = secrets.token_hex(32)
    env.write_text("".join(f"{k}={v}\n" for k, v in fields.items()))
    manifest.write_text(
        json.dumps(
            {
                "hub_id": hub,
                "hub_root_pubkey_b64": public,
                "api_endpoints": urls,
                "ca": str(root / "tls.crt"),
                "origin": origin,
                "logs": [str(root / f"{s}.log") for s in ("app", "gw1", "gw2")],
            },
            indent=2,
        )
    )
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-nodes",
            "-newkey",
            "rsa:2048",
            "-days",
            "7",
            "-subj",
            "/CN=GEO-local-test",
            "-addext",
            "subjectAltName=DNS:" + ",DNS:".join(hosts),
            "-keyout",
            str(root / "tls.key"),
            "-out",
            str(root / "tls.crt"),
        ],
        check=True,
        stderr=subprocess.PIPE,
    )
    rotate(False)


def rotate(new_epoch):
    old = json.loads(passport.read_text())["descriptor"] if passport.exists() else {}
    epoch = old.get("ledger_epoch", 1) + int(new_epoch)
    now = int(time.time())
    descriptor = dict(
        domain="geo-hub-descriptor-v1",
        hub_id=json.loads(manifest.read_text())["hub_id"],
        ledger_epoch=epoch,
        revision=old.get("revision", 0) + 1,
        api_endpoints=urls,
        issued_at=now,
        expires_at=now + 7 * 86400,
    )
    signature = SigningKey(key.read_bytes()).sign(canonical(descriptor)).signature
    passport.write_text(
        json.dumps(dict(descriptor=descriptor, root_sig_b64=b64(signature)))
    )
    if new_epoch:
        env.write_text(
            env.read_text().replace(
                f"HUB_LEDGER_EPOCH={epoch-1}\n", f"HUB_LEDGER_EPOCH={epoch}\n"
            )
        )


def check(n):
    cfg = json.loads(manifest.read_text())
    url = cfg["api_endpoints"][n - 1]
    curl = [
        "curl",
        "-sS",
        "--max-time",
        "10",
        "--noproxy",
        "*",
        "--cacert",
        cfg["ca"],
        "--resolve",
        url.split("//")[1] + ":127.0.0.1",
    ]
    origin = "Origin: " + cfg["origin"].split(",")[0]
    for headers in ([], ["-H", origin]):
        info = json.loads(
            subprocess.check_output(curl + headers + ["-f", url + "/api/v1/hub-info"])
        )
        signed = info["hub_descriptor"]
        VerifyKey(base64.b64decode(cfg["hub_root_pubkey_b64"])).verify(
            canonical(signed["descriptor"]), base64.b64decode(signed["root_sig_b64"])
        )
        if (
            signed != json.loads(passport.read_text())
            or info["hub_id"] != cfg["hub_id"]
            or info["ledger_epoch"] != signed["descriptor"]["ledger_epoch"]
        ):
            raise RuntimeError("Inconsistent hub identity")
        for method, path in (
            ("GET", "participants"),
            ("GET", "admin/equivalents"),
            ("GET", "simulator/scenarios"),
            ("POST", "integrity/verify"),
        ):
            code = subprocess.check_output(
                curl
                + headers
                + [
                    "-o",
                    "/dev/null",
                    "-w",
                    "%{http_code}",
                    "-X",
                    method,
                    f"{url}/api/v1/{path}",
                ]
            )
            if code != b"403":
                raise RuntimeError((method, path, code))
    preflight = subprocess.check_output(
        curl
        + [
            "-fi",
            "-X",
            "OPTIONS",
            "-H",
            origin,
            "-H",
            "Access-Control-Request-Method: POST",
            "-H",
            "Access-Control-Request-Headers: content-type",
            url + "/api/v1/participants",
        ],
        text=True,
    )
    if "access-control-allow-" + origin.lower() not in preflight.lower().splitlines():
        raise RuntimeError("No external client CORS grant")
    print(
        url,
        "signed revision",
        signed["descriptor"]["revision"],
        "epoch",
        info["ledger_epoch"],
        "CORS and route isolation OK",
    )


if __name__ == "__main__":
    action = sys.argv[1]
    if action == "init":
        init()
    elif action in ("rotate", "epoch"):
        rotate(action == "epoch")
    elif action == "check":
        for gateway in sys.argv[2:]:
            check(int(gateway))
    else:
        raise SystemExit("Expected init, rotate, epoch or check")
