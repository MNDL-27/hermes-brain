---
phase: "19"
slug: section-aware-references
status: validated
nyquist_compliant: true
wave_0_complete: true
created: "2026-11-14"
plan: "19-01"
requirements: [REF-01]
validated: "2026-11-14"
---

# Phase 19 — Validation Strategy

Validation covers section-aware catalog references, vault path confinement, retrieval, fallback behavior and diagnostics. Tests use temporary vaults; no live Notion service required.

## Test Infrastructure

| Property | Value |
|---|---|
| Framework | pytest (existing project suite) |
| Config file | `pyproject.toml` |
| Quick run command | `.venv/bin/python -m pytest tests/test_adapters.py tests/test_catalog.py tests/test_catalog_search.py -q` |
| Full suite command | `.venv/bin/python -m pytest -q` |
| Static checks | `.venv/bin/ruff check notion_brain tests`; `.venv/bin/mypy notion_brain` |
| Observed runtime | Focused 2.61s; full suite 11.25s |

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Behavior | Automated command | Status |
|---|---|---:|---|---|---|---|
| 19-01-01 | 01 | 1 | REF-01 | Section fragments parse separately; traversal, invalid extension and outside-vault symlink reject | `.venv/bin/python -m pytest tests/test_adapters.py -q` | Pass |
| 19-01-02 | 01 | 1 | REF-01 | Current disk markdown; literal/slug matching, nested sections and duplicate aggregation | `.venv/bin/python -m pytest tests/test_adapters.py -q` | Pass |
| 19-01-03 | 01 | 1 | REF-01 | Search selects section, displays locator, falls back to whole note and redacts warning | `.venv/bin/python -m pytest tests/test_catalog_search.py -q` | Pass |
| 19-01-04 | 01 | 1 | REF-01 | Full regression and static quality gates | `.venv/bin/python -m pytest -q && .venv/bin/ruff check notion_brain tests && .venv/bin/mypy notion_brain` | Pass |

## Sampling and Final Gate

- Focused adapter/catalog suites: **100 passed in 2.61s**.
- Full suite: **645 passed, 1 deselected in 11.25s**.
- Ruff and mypy passed.
- All REF-01 behaviors have automated tests; no manual-only verification remains.

## Sign-off

- [x] Every plan task maps to executable automated verification.
- [x] Traversal rejection, section selection, fallback and redacted warning have regression coverage.
- [x] Full test and static gates pass.
- [x] Verification fingerprint recorded in `19-VERIFICATION.md`.

**Validation status:** validated; Nyquist compliant.
