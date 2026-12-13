---
phase: 20-offline-signed-entitlement
plan: "01"
subsystem: premium-entitlement
provides:
  - Offline Ed25519-signed license verification (canonical JSON payload + base64 signature) with per-reason EntitlementError
  - `is_premium_entitled` / `load_license` / `canonical_json` / `resolve_public_key` public surface
  - `signed_license` conftest fixture that mints a throwaway keypair license per call
  - `cryptography` promoted to main dependencies
affects: [v1.5-milestone-closeout]
key-files:
  modified:
    - notion_brain/entitlement.py
    - pyproject.toml
    - uv.lock
    - tests/test_entitlement.py
    - tests/conftest.py
    - tests/test_adapters.py
    - tests/test_vault_sync.py
requirements-completed: [ENT-01]
verification: passed
status: complete
completed: 2026-11-29
---

# Phase 20 plan 01 summary

**Premium selection now requires a valid offline Ed25519-signed license.**

## Accomplishments

- `notion_brain/entitlement.py` rewritten: the "file exists and is non-empty"
  stub is gone. `load_license` reads `hermes_brain.license` (or the
  `HERMES_BRAIN_LICENSE` env), verifies the Ed25519 signature over the exact
  signed bytes, then checks schema, `obsidian` feature, and expiry. Each
  failure mode raises `EntitlementError` with a distinct `.reason`:
  `missing`, `no_public_key`, `invalid_json`, `invalid_signature`, `expired`,
  `no_obsidian_feature`.
- `is_premium_entitled(hermes_home) -> bool` keeps its signature and now
  returns `True` only when every check passes; all existing call sites
  (`adapters.py:738`, `provider.py:324`, `vault_sync.py:370`) need no change
  and their Notion fallback still works.
- `canonical_json` pins the deterministic signed input: keys sorted, compact
  separators, UTF-8. The signature binds the base64 envelope bytes, so
  hand-edited whitespace / key reordering in the file still verifies as long
  as the signature matches — no re-canonicalization on the verifier side.
- `cryptography>=42.0.0` promoted to main `dependencies` (no lazy-import
  guard, per ENT-01); dev extra kept; `uv.lock` re-locked.
- `tests/conftest.py` adds the `signed_license` fixture (fresh keypair per
  call, mints a license, sets `HERMES_BRAIN_LICENSE_PUBKEY`) plus an `autouse`
  `_clean_license_env` guard so license env vars never leak between tests.
- The six old "stub" license fixtures in `tests/test_adapters.py` and
  `tests/test_vault_sync.py` now use `signed_license`; unentitled / Notion
  fallback tests stay in place so the fallback path is still covered.
- 16 tests in `tests/test_entitlement.py` cover every reason path,
  tampered payload, wrong key, expired, missing feature, malformed envelope,
  envelope key-order independence, canonical-JSON determinism, env-var license
  (base64 and raw JSON), and the conftest round-trip.

## Verification evidence

- `uv run pytest tests/test_entitlement.py -v`: **16 passed in 0.05s.**
- Full repository suite: **661 passed, 1 deselected** (zero failures).
- Ruff: `All checks passed!`
- Mypy (`notion_brain`): `Success: no issues found in 18 source files.`
- `git status`: this plan pair (`20-01-PLAN.md`, `20-01-SUMMARY.md`) is the
  only untracked content; implementation is committed on
  `feature/section-aware-references-ref-01`.
- Manual spot-check: `canonical_json({'b':1,'a':1})` → `{"a":1,"b":1}`
  (deterministic, compact).

## Deviations and remaining scope

- **On-disk schema deviated from CONTEXT decision 1.** The CONTEXT described
  `payload` as a *JSON string* that the verifier re-canonicalizes. The
  implementation instead stores `payload` as **base64 of the exact signed
  bytes** and verifies the signature over those bytes without re-serializing.
  This is stricter and closes a re-canonicalization drift risk; documented in
  the `entitlement.py` module docstring.
- **No baked-in public key (deviation from CONTEXT decision 2).** The CONTEXT
  recommended an env var *plus* a baked-in fallback constant. There is no
  shipping key yet, so `resolve_public_key` returns `None` when
  `HERMES_BRAIN_LICENSE_PUBKEY` is unset and `load_license` raises
  `no_public_key`. Marked `ponytail:` in code — add a baked-in constant only
  at a real key ceremony (out of scope).
- **Extra failure reason `no_public_key` and extra `HERMES_BRAIN_LICENSE`
  env** beyond the CONTEXT's reason set — both additive and covered by tests.
- Deferred (not in this phase, unchanged from CONTEXT §3 out-of-scope list):
  license *issuance* CLI / keygen, production key-ceremony / pinning,
  multi-feature gating beyond `obsidian`, renewal / revocation, and expiry UI.
- Phase 20 is the **final phase of v1.5** (Phases 16-20 in `.planning/ROADMAP.md`).
  There is no "Phase 21 — observability hardening" in the roadmap; an earlier
  draft of this frontmatter named one, and that reference was removed. The
  real next action is the **v1.5 milestone closeout** (audit, then archive),
  not a new phase.
