# Background Sync Worker Failure Paths

- **Status:** Current implementation summary (FRE-15 / FRE-11.2)
- **Implementation:** `notion_brain/provider.py`
- **Active regression suite:** `tests/test_sync_lifecycle.py`

## Queue admission and worker lifecycle

`NotionBrainProvider` uses a bounded `queue.Queue`, sized by
`SYNC_QUEUE_SIZE` (1000 by default). Admission uses `put_nowait`. When the
queue is full, `sync_turn()` promptly raises `queue.Full`: it does not append an
outbox record and does not classify or write to Notion synchronously. This is
explicit backpressure which the caller must handle or retry, not an overflow
spill mechanism.

The worker catches `BaseException` around each admitted task and always calls
`task_done()` for that task. A custom interrupt-like failure therefore does not
strand later accepted work. The worker clears its own live thread reference
when it exits, without clearing a replacement worker's reference.

`on_session_end()` and `shutdown()` use bounded drain, poll, and join constants
rather than an unbounded `queue.join()`. If unfinished work remains but the
recorded worker is dead, drain can start a replacement. A genuinely blocked
worker is not duplicated: timed-out lifecycle calls preserve its identity and
leave accepted work queued for that worker.

An admitted session summary runs behind earlier accepted work and is never
executed as an inline, concurrent store after a timeout. If summary admission
fails, its normalized entry is not appended immediately. The direct outbox
fallback is allowed only after older accepted work has drained successfully,
which prevents replay from overtaking that work. If the drain times out, the
summary is not appended or reordered and `on_session_end()` raises `queue.Full`
with an explicit summary-not-persisted error instead.

## Versioned redacted JSONL outbox

The outbox is `$HERMES_HOME/notion_brain.outbox.jsonl`. Records are UTF-8 JSONL
with schema version `1` and two forms:

- `{"version":1,"type":"entry","entry":{...}}` for a normalized
  `BrainEntry`, including its `source_session_id`, after a store failure or an
  ordered session-summary fallback;
- `{"version":1,"type":"turn","user":"...","assistant":"...",
  "source_session_id":"..."}` for a raw turn whose classification failed.

Nested mapping keys and values are recursively redacted before serialization.
New outbox files are created with mode `0o600`; each append is flushed and
`fsync`ed. When a legacy final JSON record has no terminating newline, append
inserts the required record separator before the new JSON value. A failed entry
store appends one entry record, and processing then continues with later
entries in that turn. Classification failure appends the raw turn instead.
Direct calls to `_process_sync_turn()` propagate outbox
serialization/open/write failures; no home directory means there is no durable
outbox destination.

## Streaming replay and concurrent appends

When initialization has at least one configured database ID, outbox replay is
queued behind initialization's other background work. Replay supports both the
versioned records above and the original unversioned `BrainEntry` JSON shape.

Replay is streaming rather than a `Path.read_text()` or whole-file read:

1. Under the provider's outbox lock, copy the current file to a temporary
   snapshot in bounded chunks. This freezes a byte prefix and excludes appends
   only for the copy.
2. Process snapshot records one line at a time without holding the outbox lock,
   allowing classification, stores, and new appends to proceed.
3. Preserve failed or malformed records in their original order while
   continuing with later records. Their payload bytes stay unchanged; an
   unterminated final survivor acquires only the newline needed to separate it
   from a following record.
4. Under the outbox lock again, combine survivors with bytes appended after the
   snapshot. Record boundaries are terminated exactly once, so an unterminated
   survivor and a concurrent append remain independently decodable without an
   invented blank record. Flush and `fsync` a temporary final file and
   atomically install it with `os.replace`. If nothing remains, unlink the
   outbox instead.
5. Remove snapshot, survivor, and unused final temporary files, including when
   final replacement fails. A replacement failure leaves the original outbox
   bytes in place.

Raw-turn replay retains the recorded source session rather than substituting
the newly initialized session. Successful records are removed; only deferred
records and concurrent appends remain.

## Durability boundaries

This is **single-writing-process/single-provider**, **best-effort**, and
**at-least-once** recovery, not exactly-once delivery:

- `_outbox_lock` coordinates threads in one provider, not multiple processes or
  providers writing the same file.
- A crash after a remote write but before final replacement can replay that
  write, so duplicates are possible.
- Accepted work which is still only in the in-memory queue can be lost on
  `SIGKILL`, process death, or an uncompleted lifecycle drain. An enqueue-first
  write-ahead log would be required to close that gap; the current outbox is
  written on classification failure, store failure, or an ordered summary
  fallback after a successful drain, not before every successful enqueue.
  Queue-full conversation turns raise backpressure instead of being spilled.
- A bounded lifecycle timeout can return with work unfinished. It does not
  convert that work into a synchronous write or prove delivery.

The active tests covering these contracts are in
`tests/test_sync_lifecycle.py`. `tests/test_sync_lifecycle_ref.py.example` is
retained only as historical reference material.
