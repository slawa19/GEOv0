"""Validate the operator-signed public hub identity once per API startup."""

import base64
from ipaddress import ip_address
from pathlib import Path
from time import time
from urllib.parse import urlsplit

from app.config import Settings, canonicalize_http_origin
from app.core.auth.canonical import canonical_json
from app.core.auth.crypto import verify_signature
from app.schemas.hub import SignedHubDescriptor
from app.utils.exceptions import CryptoException


def _canonical_b64(value: str, size: int) -> bool:
    raw = base64.b64decode(value, validate=True)
    return len(raw) == size and base64.b64encode(raw).decode("ascii") == value


def _check_endpoints(endpoints: list[str], public: bool) -> None:
    origins = set()
    hosts = set()
    for value in endpoints:
        origin = canonicalize_http_origin(value)
        if not origin or not origin.startswith("https://") or origin in origins:
            raise RuntimeError("Expected distinct HTTPS hub origins")
        origins.add(origin)
        if public:
            host = urlsplit(origin).hostname
            hosts.add(host)
            try:
                address = ip_address(host)
            except ValueError:
                continue  # DNS resolution is outside startup validation.
            if address.is_loopback or address.is_private:
                raise RuntimeError("Public hub endpoints cannot use local IP addresses")
    if public and len(hosts) < 2:
        raise RuntimeError("Public hub requires at least two different endpoint hosts")


def load_hub_descriptor(config: Settings) -> SignedHubDescriptor | None:
    public = config.ENV in {"staging", "prod"}
    path = config.HUB_DESCRIPTOR_PATH
    key = config.HUB_ROOT_PUBKEY_B64
    if not public and not path and not key:
        return None
    if not path or not key:
        raise RuntimeError("Configure both HUB_DESCRIPTOR_PATH and HUB_ROOT_PUBKEY_B64")

    try:
        signed = SignedHubDescriptor.model_validate_json(Path(path).read_bytes())
        descriptor = signed.descriptor
        if not _canonical_b64(key, 32) or not _canonical_b64(signed.root_sig_b64, 64):
            raise ValueError("Invalid Ed25519 encoding")
        verify_signature(
            key, canonical_json(descriptor.model_dump(mode="json")), signed.root_sig_b64
        )
    except (OSError, ValueError, CryptoException):
        # Do not disclose local paths, raw descriptor contents or key material.
        raise RuntimeError("Cannot load or verify signed hub descriptor") from None

    if (descriptor.hub_id, descriptor.ledger_epoch) != (
        config.HUB_ID,
        config.HUB_LEDGER_EPOCH,
    ):
        raise RuntimeError("Hub descriptor does not match HUB_ID and HUB_LEDGER_EPOCH")
    now = int(time())
    if descriptor.issued_at > now + 300 or descriptor.expires_at <= max(
        now, descriptor.issued_at
    ):
        raise RuntimeError("Invalid hub descriptor validity period")
    _check_endpoints(descriptor.api_endpoints, public)
    return signed
