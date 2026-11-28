"""ENT-01 Ed25519 license verification (signed license, offline trust anchor)."""

from __future__ import annotations

import base64
import binascii
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from notion_brain import entitlement
from notion_brain.entitlement import (
    EntitlementError,
    LICENSE_ENV,
    PUBKEY_ENV,
    canonical_json,
    is_premium_entitled,
    load_license,
    resolve_public_key,
)


@pytest.fixture(autouse=True)
def _clean_license_env(monkeypatch):
    monkeypatch.delenv(PUBKEY_ENV, raising=False)
    monkeypatch.delenv(LICENSE_ENV, raising=False)


def _keypair():
    private_key = Ed25519PrivateKey.generate()
    pubkey_b64 = base64.b64encode(private_key.public_key().public_bytes_raw()).decode()
    return private_key, pubkey_b64


def _issue(private_key, payload) -> str:
    """Envelope JSON text: base64(canonical_json(payload)) signed by private_key."""
    body = canonical_json(payload)
    signature = private_key.sign(body)
    return json.dumps({"payload": base64.b64encode(body).decode(), "signature": base64.b64encode(signature).decode()})


def _valid_payload(**overrides) -> dict:
    payload = {"subject": "acme", "issued_at": "2026-01-01T00:00:00Z", "expires_at": "2099-01-01T00:00:00Z", "features": ["obsidian"]}
    payload.update(overrides)
    return payload


def _write_license(tmp_path, text: str):
    (tmp_path / "hermes_brain.license").write_text(text, encoding="utf-8")


def test_valid_file_license(tmp_path, monkeypatch):
    private_key, pubkey_b64 = _keypair()
    monkeypatch.setenv(PUBKEY_ENV, pubkey_b64)
    _write_license(tmp_path, _issue(private_key, _valid_payload()))
    result = load_license(tmp_path)
    assert result["subject"] == "acme"
    assert result["features"] == ["obsidian"]
    assert result["reason"] is None
    assert is_premium_entitled(tmp_path)


def test_missing_license(tmp_path):
    with pytest.raises(EntitlementError) as exc:
        load_license(tmp_path)
    assert exc.value.reason == "missing"
    assert not is_premium_entitled(tmp_path)


def test_no_public_key(tmp_path, monkeypatch):
    private_key, _ = _keypair()
    _write_license(tmp_path, _issue(private_key, _valid_payload()))
    with pytest.raises(EntitlementError) as exc:
        load_license(tmp_path)
    assert exc.value.reason == "no_public_key"
    assert not is_premium_entitled(tmp_path)


def test_malformed_public_key(tmp_path, monkeypatch):
    private_key, _ = _keypair()
    _write_license(tmp_path, _issue(private_key, _valid_payload()))
    for bad in ("not-base64!!!", "AAAA", base64.b64encode(b"short").decode()):
        monkeypatch.setenv(PUBKEY_ENV, bad)
        assert resolve_public_key() is None


def test_env_var_base64_license(tmp_path, monkeypatch):
    private_key, pubkey_b64 = _keypair()
    monkeypatch.setenv(PUBKEY_ENV, pubkey_b64)
    envelope = _issue(private_key, _valid_payload())
    monkeypatch.setenv(LICENSE_ENV, base64.b64encode(envelope.encode()).decode())
    assert is_premium_entitled(tmp_path)


def test_env_var_raw_json_license(tmp_path, monkeypatch):
    private_key, pubkey_b64 = _keypair()
    monkeypatch.setenv(PUBKEY_ENV, pubkey_b64)
    monkeypatch.setenv(LICENSE_ENV, _issue(private_key, _valid_payload()))
    assert is_premium_entitled(tmp_path)
    monkeypatch.delenv(LICENSE_ENV)


def test_tampered_payload_fails(tmp_path, monkeypatch):
    private_key, pubkey_b64 = _keypair()
    monkeypatch.setenv(PUBKEY_ENV, pubkey_b64)
    envelope = json.loads(_issue(private_key, _valid_payload()))
    body = json.loads(base64.b64decode(envelope["payload"]))
    body["subject"] = "mallory"
    envelope["payload"] = base64.b64encode(json.dumps(body, sort_keys=True).encode()).decode()
    _write_license(tmp_path, json.dumps(envelope))
    with pytest.raises(EntitlementError) as exc:
        load_license(tmp_path)
    assert exc.value.reason == "invalid_signature"


def test_wrong_key_fails(tmp_path, monkeypatch):
    signer, _ = _keypair()
    _, pubkey_b64 = _keypair()
    monkeypatch.setenv(PUBKEY_ENV, pubkey_b64)
    _write_license(tmp_path, _issue(signer, _valid_payload()))
    with pytest.raises(EntitlementError) as exc:
        load_license(tmp_path)
    assert exc.value.reason == "invalid_signature"


def test_key_order_independence(tmp_path, monkeypatch):
    """Envelope JSON key order is irrelevant — the signature binds bytes, not text."""
    private_key, pubkey_b64 = _keypair()
    monkeypatch.setenv(PUBKEY_ENV, pubkey_b64)
    envelope = json.loads(_issue(private_key, _valid_payload()))
    reversed_envelope = {"signature": envelope["signature"], "payload": envelope["payload"]}
    _write_license(tmp_path, json.dumps(reversed_envelope))
    assert is_premium_entitled(tmp_path)


def test_expired_license(tmp_path, monkeypatch):
    private_key, pubkey_b64 = _keypair()
    monkeypatch.setenv(PUBKEY_ENV, pubkey_b64)
    _write_license(tmp_path, _issue(private_key, _valid_payload(expires_at="2020-01-01T00:00:00Z")))
    with pytest.raises(EntitlementError) as exc:
        load_license(tmp_path)
    assert exc.value.reason == "expired"
    assert not is_premium_entitled(tmp_path)


def test_missing_obsidian_feature(tmp_path, monkeypatch):
    private_key, pubkey_b64 = _keypair()
    monkeypatch.setenv(PUBKEY_ENV, pubkey_b64)
    _write_license(tmp_path, _issue(private_key, _valid_payload(features=["github"])))
    with pytest.raises(EntitlementError) as exc:
        load_license(tmp_path)
    assert exc.value.reason == "no_obsidian_feature"


def test_invalid_json_content(tmp_path, monkeypatch):
    _, pubkey_b64 = _keypair()
    monkeypatch.setenv(PUBKEY_ENV, pubkey_b64)
    _write_license(tmp_path, "stub")
    with pytest.raises(EntitlementError) as exc:
        load_license(tmp_path)
    assert exc.value.reason == "invalid_json"


def test_invalid_payload_b64(tmp_path, monkeypatch):
    _, pubkey_b64 = _keypair()
    monkeypatch.setenv(PUBKEY_ENV, pubkey_b64)
    _write_license(tmp_path, json.dumps({"payload": "!!bad!!", "signature": base64.b64encode(b"sig" * 16).decode()}))
    with pytest.raises(EntitlementError) as exc:
        load_license(tmp_path)
    assert exc.value.reason == "invalid_json"


def test_canonical_json_is_deterministic():
    payload = _valid_payload()
    assert canonical_json(payload) == canonical_json(dict(reversed(list(payload.items()))))
    assert canonical_json(payload) == json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def test_signed_license_conftest_fixture(tmp_path, signed_license):
    signed_license(tmp_path)
    assert is_premium_entitled(tmp_path)
    signed_license(tmp_path, features=["obsidian", "github"])
    result = load_license(tmp_path)
    assert result["features"] == ["obsidian", "github"]


def test_explicit_b64decode_guard():
    with pytest.raises((binascii.Error, ValueError)):
        base64.b64decode("not base64 !!!", validate=True)
