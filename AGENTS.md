# AGENTS.md — Autonomous Agent Directives

## No Local Builds — Use GitHub CI

> **STRICT BUILD & TEST POLICY:** NEVER run `./gradlew`, `npm run build`, `tsc`, `pytest`, `docker build`, or full test suites locally on `dockerhost`. All compilation, unit tests, linting, and Docker builds MUST run on GitHub Actions CI. After making changes, commit and push to your working branch, then run `gh run watch` (or `gh run list --limit 3`) to monitor CI. If CI fails, inspect logs with `gh run view <run-id> --log-failed` and fix the issue.

Welcome to `hermes-brain`. Read this file before planning or executing any task.

---

## 1. Environment & Verification Commands

On `dockerhost`, do NOT run full `pytest`, `ruff`, `mypy`, or package builds locally — push your working branch and verify on GitHub Actions CI (`.github/workflows/ci.yml`) with `gh run watch` / `gh run view <run-id> --log-failed`.

- **Python runtime:** Python 3.11+
- **Run test suite (in CI):** `pytest -q`
- **Lint (in CI):** `ruff check notion_brain tests`
- **Typecheck (in CI):** `mypy`

Always ensure GitHub Actions CI passes with zero failures before proposing a plan or merging a Pull Request.

---

## 2. Security & Redaction Boundaries (For "Sentinel" 🛡️)

1. **Review Historical Fixes First:**
   - Read `.jules/sentinel.md` before scanning.
   - The following vulnerability classes are ALREADY resolved in `main`:
     - Status property secret redaction (`store.py:status_property`).
     - Exception context chaining (`from None` in `provider.py`).
     - Secret redaction regexes for Anthropic (`sk-ant-`), OpenAI (`sk-proj-`), Google (`AIza`), Bearer tokens, Stripe, GitHub, Slack tokens (`schema.py`).
     - Quoted secret redaction (`api_key="..."`).
   - **DO NOT** re-propose fixes for any of the above. They are verified and passing in `main`.

2. **Deduplication Rule:**
   - Never create a PR for an issue already addressed in `.jules/sentinel.md` or git history.
   - Never create duplicate PRs if a fix is already in `main` or in an open PR.

3. **No Security Theater:**
   - If no actionable, high-impact security vulnerability is found in the current codebase, **DO NOT create a PR**. Exit cleanly.
   - Do not reformat code, rewrite working exceptions, or introduce unnecessary wrappers under the guise of security.

---

## 3. High-Value Maintenance Tasks (If Scheduled)

When running scheduled maintenance or proactive tasks, prioritize:
1. **Real Test Coverage Gaps:** Add missing tests for uncovered branches in `tests/`.
2. **Dependency Hygiene:** Flag or bump dependencies with published CVEs.
3. **Schema Durability:** Ensure new Notion API property helpers strictly enforce input validation and sanitization.
