# Troubleshooting

Common setup failures and how to recover. Most issues fall into one of five buckets.

## 1. "I get `unauthorized` from Notion"

**Cause:** the integration token is missing, wrong, or the integration has not been shared with the target page.

**Fix:**

1. Confirm `NOTION_API_KEY` is set and starts with `ntn_`.
2. Open the Notion page you want as the brain parent.
3. Click `•••` → `Connections` → add your integration.
4. Re-run `python -m notion_brain health`.

If you skip step 3, the token is valid but cannot see any page — Notion returns `unauthorized` for an empty workspace.

## 2. "Bootstrap created the page but no databases"

**Cause:** a previous bootstrap partially completed and left an inconsistent cache.

**Fix:**

```bash
rm "$HERMES_HOME/notion_brain.json"
python -m notion_brain health    # auto-repairs schema mismatches
```

The cache is safe to delete — bootstrap recreates it from whatever exists in Notion.

## 3. "Heuristics missed something I said"

**Cause:** the classifier is regex-based and intentionally conservative. It catches roughly 70% of actionable items.

**Fix:** for anything critical, call `notion_brain_remember` explicitly instead of relying on auto-capture. Auto-capture is for the long tail; explicit calls are for the things you cannot afford to lose.

See [Automatic Capture](../README.md#automatic-capture) in the README for the full trigger list.

## 4. "Secret redaction stripped something legitimate"

**Cause:** the generic fallback regex matches `api_key=`, `token=`, `password=`, `secret=` anywhere in the text, including in code snippets and config examples.

**Fix:** none today — the redactor runs blindly to avoid leaks. If you need to store a non-secret string that matches the pattern, rename the variable (e.g. `api_key` → `apiKey` in your example).

## 5. "Background sync failed or memories are missing after a restart"

**Cause:** background classification and Notion writes log failures instead of blocking the agent loop. Classification failure or a failed entry store can leave work in the local recovery outbox. A full sync queue instead raises `queue.Full` as explicit backpressure; that rejected turn is not spilled to the outbox or written synchronously.

**Fix:**

1. Check stderr for `NotionBrainProvider` messages about sync admission, worker, store, outbox, replay, or drain failures, and handle any `queue.Full` by retrying after older work drains. Persistent Notion errors may mean the token was revoked or the integration was unshared. A session-summary fallback which cannot drain older work raises `queue.Full` without appending the summary out of order.
2. Look for `$HERMES_HOME/notion_brain.outbox.jsonl`. This versioned, redacted JSONL file contains normalized entries and raw turns from classification failures awaiting recovery. Do not delete or edit it while the provider is running. If no `hermes_home` was configured, there is no outbox destination.
3. Start the provider again with a valid configuration and databases available. Initialization queues replay automatically. Successful records are removed; failed or malformed records remain in their original order, and appends made during replay are preserved for a later pass. Legacy unterminated final records are newline-separated from later appends during append and compaction.

`python -m notion_brain health` can diagnose workspace configuration, but a healthy report or a drained worker is **not proof of exactly-once delivery**. Replay is single-provider, best-effort, and at-least-once: a crash can repeat a completed remote write, and queued-but-unprocessed in-memory work can still be lost on `SIGKILL` or process death. For critical facts, verify the destination or use `notion_brain_remember` and confirm its result.

## 6. "`pip install hermes-brain` fails"

**Cause:** the package may not be on PyPI yet for your version.

**Fix:** install from source:

```bash
git clone https://github.com/MNDL-27/hermes-brain.git
cd hermes-brain
pip install -e .
```

If you need a stable release, check the [Releases page](https://github.com/MNDL-27/hermes-brain/releases) for the latest tag.

## Health check cheat sheet

```bash
python -m notion_brain health    # prints health report, auto-repairs schema mismatches
python -m notion_brain url       # prints the Notion URL of the Hermes Brain page
python -m notion_brain reset     # archive and recreate mismatched databases
```

Run `health` first whenever something looks off. It is the only command that auto-repairs.

## Still stuck?

Open an issue with:

1. The exact command you ran.
2. The exact output (redact any tokens).
3. Output of `python -m notion_brain health`.

Without these three, debugging is guesswork.
