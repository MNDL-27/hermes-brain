# Phase 20: Offline Signed Entitlement (ENT-01)

**Requirement:** ENT-01 — Premium selection verifies an offline Ed25519-signed
license (canonical JSON payload + base64 signature) carrying subject,
issued/expiry dates and an `obsidian` feature. Invalid, expired or missing
licenses raise a clear `EntitlementError` and fall back to Notion. The signing
dependency is `cryptography`; tests use a throwaway keypair.

---

## 1. Current State (the stub being replaced)

`notion_brain/entitlement.py` (16 lines) is a local stub:

```python
class EntitlementError(PermissionError): ...

def is_premium_entitled(hermes_home) -> bool:
    license_path = Path(hermes_home).expanduser() / "hermes_brain.license"
    return license_path.is_file() and bool(license_path.read_bytes().strip())
```

Gate = "file exists and is non-empty". Content is never read, no signature,
no expiry, no feature check. `cryptography` is currently a **dev-only**
dependency (`cryptography>=42.0.0` in `[dev]` extras, `pyproject.toml:43`).

**Existing wiring (already correct, keep as-is):**
- `notion_brain/adapters.py:734` `get_adapter("obsidian", ...)` — calls
  `is_premium_entitled(hermes_home)`; raises
  `EntitlementError("Obsidian storage requires premium. Free tier fallback:
  Notion storage.")` when unentitled.
- `notion_brain/provider.py:207-222` — catches `adapters.EntitlementError`,
  logs a warning, falls back to `self._adapter_name = "notion"`.
- `notion_brain/provider.py:324` `vault_status()` — reports `entitled`.
- `notion_brain/vault_sync.py:370` `status()` — calls
  `is_premium_entitled(home)`; `vault_sync.py:388-391` catches
  `EntitlementError` and sets `result["entitled"] = False`.
- `notion_brain/__main__.py:254` — CLI `_cmd_vault_sync` catches
  `EntitlementError`, prints `error: ...` (redacted), exits `2`.

So the **contract to replace is just the two symbols in
`notion_brain/entitlement.py`**: keep `EntitlementError` (same MRO,
`PermissionError` subclass) and keep `is_premium_entitled(hermes_home) ->
bool` signature working, but make the check real.

---

## 2. Decisions (confirmed / recommended — review at gate)

> The discuss-phase free-text prompt timed out twice. The following are my
> recommended defaults, chosen to stay within ENT-01's locked constraints and
> to keep the diff minimal. **Flag any that are wrong; adjust the plan
> before execution.**

1. **On-disk schema — single JSON file.** One `hermes_brain.license`:
   ```json
   { "payload": "<canonical-JSON string>", "signature": "<base64>" }
   ```
   - `payload` is the **canonical JSON** serialization of the license fields
     (RFC 8785 / deterministic): `{"subject": ..., "issued_at": ...,
     "expires_at": ..., "features": ["obsidian"]}`.
   - `signature` = `base64(ed25519_sign(payload_bytes))` where
     `payload_bytes` is the exact byte form signed. The verifier re-canonicalizes
     and re-signs-checks over the **same bytes**.
   - Keeping it one file means the existing `license_path.is_file()` checks
     and all call sites need no file-layout change.

2. **Public key — env var with baked-in fallback.**
   - Primary: env `HERMES_BRAIN_LICENSE_PUBKEY` (base64 raw 32-byte
     Ed25519 pubkey).
   - Fallback: a module-level constant in `entitlement.py` (the shipping
     public key; never a private key).
   - This is what lets **tests** inject a throwaway keypair via the env var
     without touching the baked-in constant, while production has a stable
     default. No file-based pubkey (avoids a second on-disk trust anchor a
     user could trivially rewrite to self-authorize).

3. **Runtime behavior on failure — no grace, no notice file.**
   - Invalid signature / unparseable / wrong schema / missing `obsidian`
     feature / expired / missing file → return `False` from
     `is_premium_entitled`, and let the existing `get_adapter` path raise
     `EntitlementError` with a **reason-bearing message** (e.g.
     `"license expired", "license signature invalid", "license missing obsidian feature"`).
   - No grace period (YAGNI), no downgrade notice file. The `EntitlementError`
     text is already redacted and surfaced at `__main__.py:254` and
     `provider.py:213`.

4. **cryptography — promote to main, keep in dev.**
   - Add `cryptography>=42.0.0` to the main `dependencies` list
     (`pyproject.toml:19`). Leave the dev entry (dev install still works).
   - **No lazy-import guard.** ENT-01 declares `cryptography` the signing
     dependency; the module may `from cryptography.hazmat... import
     Ed25519` at import time. Fails loud at install if missing.

---

## 3. Scope

**In scope (Phase 20 deliverable):**
- Rewrite `notion_brain/entitlement.py`:
  - `EntitlementError` — unchanged MRO; may gain a `.reason` attribute for
    the call sites that want to phrase the fallback message.
  - `is_premium_entitled(hermes_home) -> bool` — real verification:
    read license, parse, canonicalize, verify Ed25519 sig, check
    `obsidian` feature present, check `expires_at` not in the past,
    return `True` only when every check passes.
  - Helper `load_license(hermes_home)` returning a normalized dict
    (`subject`, `issued_at`, `expires_at`, `features`, `reason: str | None`),
    or raising `EntitlementError` with a clear reason.
  - Public-key resolution (env var → baked-in constant).
  - Canonical-JSON serializer (deterministic key order + `separators`).
- `pyproject.toml` — add `cryptography>=42.0.0` to main deps.
- Tests (`tests/test_entitlement.py`, new):
  - Throwaway Ed25519 keypair generated in-test; license written to
    `tmp_path`; env var pointed at the test pubkey.
  - Cases: valid license → `True`; expired → `False`; missing `obsidian`
    feature → `False`; tampered payload → `False`; missing file → `False`;
    corrupt JSON → `False`; unparseable base64 sig → `False`.
  - A round-trip: sign with test private key, verify with test public key.

**Out of scope (defer, do NOT do in Phase 20):**
- License *issuance* CLI / keygen tool (`hermes-brain license create`).
  ENT-01 covers verification only.
- Real production public-key ceremony / pinning infra.
- Multi-feature licenses beyond `obsidian` (schema allows `features: [...]`
  but only `obsidian` is gated).
- Renewal / revocation / CRL-style checking.
- UI / desktop notification of expiry.

---

## 4. Interfaces

### `entitlement.py` public surface (after Phase 20)
```python
class EntitlementError(PermissionError):
    """Raised when a premium adapter is selected without a valid license."""
    def __init__(self, message: str, *, reason: str | None = None) -> None:
        super().__init__(message)
        self.reason = reason

def is_premium_entitled(hermes_home: str | Path) -> bool:
    """True iff a valid, unexpired, `obsidian`-feature license is present."""

def load_license(hermes_home: str | Path) -> dict:
    """Parse + verify; returns normalized fields or raises EntitlementError.

    Keys on success: subject, issued_at, expires_at, features, reason=None.
    On failure raises EntitlementError with reason in {"missing","invalid_json",
    "invalid_signature","expired","no_obsidian_feature"}.
    """

def canonical_json(payload: dict) -> bytes:
    """Deterministic byte form used as the signed input. Keys sorted,
    separators (",", ":"), UTF-8. RFC-8785-compatible."""

def resolve_public_key() -> bytes:
    """env HERMES_BRAIN_LICENSE_PUBKEY (base64) else baked-in constant."""

_BAKED_IN_PUBLIC_KEY: bytes  # 32-byte Ed25519, base64-decoded
```

### License payload (canonical JSON)
```json
{
  "features": ["obsidian"],
  "issued_at": "2026-11-29T00:00:00Z",
  "expires_at": "2027-11-29T00:00:00Z",
  "subject": "user@example.com"
}
```
- `issued_at` / `expires_at`: ISO-8601 UTC, `Z` suffix.
- `features`: list; gate requires `"obsidian"` present.
- `subject`: opaque string (display only; not enforced).

### On-disk file
```json
{
  "payload": "{\"features\":[\"obsidian\"],\"issued_at\":\"...\",\"expires_at\":\"...\",\"subject\":\"user@example.com\"}",
  "signature": "<base64 of ed25519(payload_bytes)>"
}
```
- `payload` value is the **string** form (so the file is one JSON object).
  Verifier re-canonicalizes `json.loads(payload_string)` → `canonical_json` →
  bytes, then verifies the signature over those bytes. This makes a hand-edited
  `payload` (reordered keys, whitespace) still pass **if and only if** the
  signature matches the re-canonicalized bytes.
- `signature` is base64 of the raw 64-byte Ed25519 signature.

### Call-site changes
- **None.** All existing callers keep working because
  `is_premium_entitled(hermes_home) -> bool` signature is unchanged.
- `adapters.py:739` message can be improved to embed `reason` (optional
  polish, low priority).

---

## 5. Risks / Open Questions

- **Canonicalization must be byte-exact between signer and verifier.** If a
  future issuer (out of scope) signs a *different* canonical form, every
  existing license breaks. Mitigation: pin the canonicalization in
  `entitlement.py` only; document the exact `separators`/sort contract in a
  module docstring.
- **Baked-in public key.** Shipping a constant means the license format is
  coupled to that key. If the key is ever rotated, old licenses stop
  verifying. Out of scope; note for a future "key rotation" phase.
- **Clock skew on `expires_at`.** No tolerance band; a machine clock in the
  future treats a valid license as expired. ENT-01 says "expired ... raise
  EntitlementError" — strict is the spec. (Grace period was considered and
  dropped as YAGNI; revisit if user complaints arise.)
- **`cryptography` on unusual platforms.** Has wheels for common targets;
  sdist build needs `rust`. Acceptable — same as any modern Python project.
- **Tests need the env var set/unset around each test** so the baked-in
  fallback never leaks into test results. Use `monkeypatch.setenv`/
  `delenv` (or `delenv` + `setenv`) per test.
- **Existing test fixtures write `hermes_brain.license` = "stub"**
  (`tests/test_adapters.py:227,381,655`, `tests/test_vault_sync.py:150,185,213`).
  Those "stub" files will now **fail** verification. Each such fixture must
  be updated to either (a) produce a real signed license using the in-test
  keypair, or (b) point the env at a matching pubkey and sign a valid
  payload. **This is the main cross-test ripple** — enumerate all sites
  during planning.

---

## 6. Verification Plan (for the plan, not the discuss doc)

- `uv run pytest tests/test_entitlement.py -v` — new suite green.
- `uv run pytest` — full suite green (all 293+ current tests; updated
  stub-fixture tests included).
- `ruff check .` / `mypy .` clean.
- Manual: `python -c "from notion_brain.entitlement import canonical_json;
  print(canonical_json({'b':1,'a':1}).decode())"` → `{"a":1,"b":1}`
  (deterministic, compact).
- Manual: build a license in a scratch script with a throwaway keypair,
  set `HERMES_BRAIN_LICENSE_PUBKEY`, run
  `python -m notion_brain vault-sync status --home <tmp>` and see
  `entitled: true` with a valid license; remove license → `entitled: false`.

---

## 7. Open Questions for User (re-raise at gate if still idle)

1. **License format** — single-JSON-file vs two-file vs PEM armor?
   (Recommendation: single file.)
2. **Public-key source** — env var + baked-in fallback vs file in
   hermes_home vs baked-in only? (Recommendation: env + baked-in.)
3. **Grace period on expiry** — none (strict), or N days?
   (Recommendation: none, YAGNI.)
4. **Downgrade notice file** — write one on failure, or rely on the
   existing `EntitlementError` log line? (Recommendation: rely on existing
   log.)
5. **cryptography in main deps** — keep in dev too, or remove?
   (Recommendation: keep in dev; least churn.)
6. **Cross-test fixture ripple** — OK to update the 6 "stub" license
   fixtures to use the in-test keypair, or should they be left
   un-entitled (testing the fallback path)? (Recommendation: split —
   most become real-signed; a couple intentionally stay
   un-entitled to keep the fallback covered.)
