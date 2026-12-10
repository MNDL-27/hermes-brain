"""Offline Ed25519-signed premium entitlement (ENT-01).

License layout — a single JSON file ``hermes_brain.license``::

    {"payload": "<base64(canonical JSON bytes)>",
     "signature": "<base64(ed25519_sign(payload_bytes))>"}

``payload`` is base64 of the **exact bytes signed**. The verifier decodes the
envelope, verifies the signature over those bytes with Ed25519, and only then
parses the payload — the signature is never checked against a
re-serialization, so a canonicalization drift on either side cannot silently
switch the signed input. Signers (see ``canonical_json``) serialize keys
sorted with compact separators; the format tolerates issuer differences only
via the base64 envelope itself, not by re-hashing payload text.

Trust anchor is the public key from ``HERMES_BRAIN_LICENSE_PUBKEY``
(base64, raw 32-byte Ed25519). No private key or key material lives in this
repo.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

LICENSE_FILENAME = "hermes_brain.license"
PUBKEY_ENV = "HERMES_BRAIN_LICENSE_PUBKEY"
LICENSE_ENV = "HERMES_BRAIN_LICENSE"
REQUIRED_FEATURE = "obsidian"


class EntitlementError(PermissionError):
    """Raised when a premium adapter is selected without a valid license."""

    def __init__(self, message: str, *, reason: str | None = None) -> None:
        super().__init__(message)
        self.reason = reason


def canonical_json(payload: dict) -> bytes:
    """Deterministic byte form signed/encoded in a license payload.

    Keys sorted, compact separators, UTF-8. Signing-side only; the verifier
    never re-serializes the payload (see module docstring).
    """
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return text.encode("utf-8")


def resolve_public_key() -> bytes | None:
    """Public key from ``HERMES_BRAIN_LICENSE_PUBKEY`` (base64, 32 raw bytes).

    Returns ``None`` when unset or malformed. ponytail: no baked-in fallback
    constant — no shipping key exists; add one only at a real key ceremony.
    """
    raw = os.environ.get(PUBKEY_ENV, "").strip()
    if not raw:
        return None
    try:
        key = _b64decode(raw)
    except (binascii.Error, ValueError):
        return None
    return key if len(key) == 32 else None


def load_license(hermes_home: str | Path) -> dict:
    """Parse and verify the premium license.

    Raises :class:`EntitlementError` with ``reason`` in
    ``{missing, no_public_key, invalid_json, invalid_signature, expired,
    no_obsidian_feature}``; returns ``{subject, issued_at, expires_at, features}``.
    """
    raw = _read_license_bytes(hermes_home)
    if raw is None:
        raise EntitlementError("premium license missing", reason="missing")

    pubkey = resolve_public_key()
    if pubkey is None:
        raise EntitlementError("license public key not configured", reason="no_public_key")

    envelope = _parse_json(raw, "license content invalid")
    if not isinstance(envelope, dict) or not isinstance(envelope.get("payload"), str) or not isinstance(envelope.get("signature"), str):
        raise EntitlementError("license schema invalid", reason="invalid_json")

    try:
        payload_bytes = _b64decode(envelope["payload"])
        signature = _b64decode(envelope["signature"])
    except (binascii.Error, ValueError):
        raise EntitlementError("license encoding invalid", reason="invalid_json") from None

    try:
        Ed25519PublicKey.from_public_bytes(pubkey).verify(signature, payload_bytes)
    except (InvalidSignature, ValueError):
        raise EntitlementError("premium license signature invalid", reason="invalid_signature") from None

    data = _parse_json(payload_bytes, "license payload invalid")
    if not isinstance(data, dict):
        raise EntitlementError("license payload invalid", reason="invalid_json")

    features = data.get("features")
    expires_at = data.get("expires_at")
    if not isinstance(features, list):
        raise EntitlementError("license features invalid", reason="invalid_json")
    expiry = _parse_expiry(expires_at)
    if expiry is None:
        raise EntitlementError("license expiry invalid", reason="invalid_json")
    if expiry <= datetime.now(timezone.utc):
        raise EntitlementError("premium license expired", reason="expired")
    if REQUIRED_FEATURE not in features:
        raise EntitlementError(f"premium license missing {REQUIRED_FEATURE} feature", reason="no_obsidian_feature")

    return {
        "subject": data.get("subject"),
        "issued_at": data.get("issued_at"),
        "expires_at": expires_at,
        "features": list(features),
        "reason": None,
    }


def is_premium_entitled(hermes_home: str | Path) -> bool:
    """True iff a valid, unexpired license carrying ``obsidian`` is present."""
    try:
        load_license(hermes_home)
    except EntitlementError:
        return False
    return True


# --- internals ---------------------------------------------------------------


def _b64decode(text: str) -> bytes:
    padded = text.strip()
    return base64.b64decode(padded + "=" * (-len(padded) % 4), validate=True)


def _read_license_bytes(hermes_home: str | Path) -> bytes | None:
    """License bytes from ``HERMES_BRAIN_LICENSE`` (base64 or raw JSON) or file."""
    from_env = os.environ.get(LICENSE_ENV)
    if from_env and from_env.strip():
        try:
            return _b64decode(from_env)
        except (binascii.Error, ValueError):
            return from_env.encode("utf-8")
    path = Path(hermes_home).expanduser() / LICENSE_FILENAME
    try:
        data = path.read_bytes()
    except OSError:
        return None
    return data or None


def _parse_json(raw: bytes, message: str) -> object:
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise EntitlementError(message, reason="invalid_json") from None


def _parse_expiry(value: object) -> datetime | None:
    """Parse an ISO-8601 timestamp; naive values are assumed UTC. None when malformed."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
