---
phase: 20-offline-signed-entitlement
verified: 2026-11-29
status: passed
score: "ENT-01 verified"
gaps: []
covered_files:
  - .planning/phases/20-offline-signed-entitlement/20-01-PLAN.md
  - .planning/phases/20-offline-signed-entitlement/20-01-SUMMARY.md
  - notion_brain/entitlement.py
  - tests/test_entitlement.py
  - tests/conftest.py
  - tests/test_adapters.py
  - tests/test_vault_sync.py
closed:
  - truth: Premium selection verifies an offline Ed25519-signed license (canonical JSON payload + base64 signature) with subject, issued/expiry dates and an obsidian feature; each failure mode raises a reason-bearing EntitlementError and premium selection falls back to Notion.
    requirements: [ENT-01]
    evidence: tests/test_entitlement.py::test_valid_file_license, test_missing_license, test_no_public_key, test_malformed_public_key, test_env_var_base64_license, test_env_var_raw_json_license, test_tampered_payload_fails, test_wrong_key_fails, test_key_order_independence, test_expired_license, test_missing_obsidian_feature, test_invalid_json_content, test_invalid_payload_b64, test_canonical_json_is_deterministic, test_signed_license_conftest_fixture, test_explicit_b64decode_guard
  - truth: All existing is_premium_entitled call sites (adapters, provider, vault_sync) keep their contracts: entitled obsidian selection and Notion fallback remain covered.
    requirements: [ENT-01]
    evidence: tests/test_adapters.py::test_get_adapter_entitlement_and_defaults, test_provider_premium_selection_falls_back_when_unentitled, test_provider_selects_entitled_obsidian_adapter, test_provider_premium_prefetch_skips_notion_cache, test_provider_search_merges_entitled_vault_rows; tests/test_vault_sync.py::test_bootstrap_requires_entitlement
---

# Phase 20 verification record

Phase 20 ENT-01 passed.

## Verification scope

- Entitlement suite: **16 passed in 0.14s** (`tests/test_entitlement.py`, 16 tests incl. every `EntitlementError` reason path, key-order independence, determinism, env-var injection and the `signed_license` fixture round-trip).
- Call-site suites: `tests/test_adapters.py` and `tests/test_vault_sync.py` premium/fallback tests green within the full run.
- Full repository suite: **661 passed, 1 deselected in 12.11s**.
- Ruff: clean (`.venv/bin/ruff check .`).
- Mypy: clean (`.venv/bin/mypy .`, 58 source files).
- No live Notion API, no network, no shipped private key; `cryptography` promoted to main dependencies in `pyproject.toml`/`uv.lock`.

## Scope result

`notion_brain/entitlement.py` replaces the stub with offline Ed25519 license verification: `load_license` verifies the signature over the exact canonical-JSON signed bytes, then checks schema, `obsidian` feature and expiry; `missing`, `no_public_key`, `invalid_json`, `invalid_signature`, `expired` and `no_obsidian_feature` each raise a distinct `EntitlementError` reason. `is_premium_entitled` keeps its source-compatible signature, and every existing call site needs no change.
