---
phase: 19-section-aware-references
plan: "01"
subsystem: obsidian-catalog
provides:
  - Section-aware Obsidian storage references with vault-confined path resolution
  - Disk-backed markdown retrieval with literal/slug heading matching, duplicate aggregation and nested sections
  - Provider search that returns referenced section content and warns/falls back to full note when missing
affects: [20-offline-signed-entitlement]
key-files:
  modified:
    - notion_brain/adapters.py
    - notion_brain/provider.py
    - tests/test_adapters.py
    - tests/test_catalog_search.py
requirements-completed: [REF-01]
status: complete
completed: 2026-11-14
---

# Phase 19 plan 01 summary

**Catalog references can target markdown sections in Obsidian notes.**

## Accomplishments

- `resolve_storage_ref` strips section fragments and keeps path validation confined to the vault; invalid paths and outside-vault symlinks are rejected.
- `resolve_storage_section` returns the resolved path and optional fragment.
- `get_note_content` reads the current markdown directly from disk, including unindexed notes.
- `get_section_content` matches heading text case-insensitively or by normalized slug, includes nested headings, and concatenates duplicate matching sections in document order.
- Provider search exposes `absolute_path#section`, uses section markdown as returned content, and logs a redacted warning while retaining whole-note content when the section is missing.
- Tests cover resolution, traversal/symlink rejection, disk reads, heading/slug matching, nested and duplicate headings, full-note fallback, warning redaction, and provider replacement of stale indexed content.

## Verification evidence

- Focused adapter/catalog suites: **100 passed in 2.61s**.
- Full repository suite: **645 passed, 1 deselected in 11.25s**.
- Ruff: clean.
- Mypy: clean (18 source files).
- `git status` before closeout was clean; implementation already exists in committed changes including `cf28185`.

## Deviations and remaining scope

- No implementation deviation identified. Phase 20 signed entitlement remains separate.
