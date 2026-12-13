"""Regression tests for background-sync lifecycle and the local outbox."""

from __future__ import annotations

import json
import os
import queue
import stat
import threading
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any, BinaryIO, cast

import pytest

from notion_brain import bootstrap
from notion_brain import schema as S
from notion_brain.provider import (
    OUTBOX_FILENAME,
    OUTBOX_SCHEMA_VERSION,
    NotionBrainProvider,
)

_WAIT_TIMEOUT_SECONDS = 2.0


class _CustomTaskFailure(BaseException):
    """A task failure which is not an Exception subclass."""


def _provider(tmp_path: Path, session_id: str = "sync-test") -> NotionBrainProvider:
    provider = NotionBrainProvider()
    provider._session_id = session_id
    provider._hermes_home = str(tmp_path)
    return provider


def _outbox(provider: NotionBrainProvider) -> Path:
    path = provider._outbox_path()
    assert path is not None
    return path


def _record_line(record: dict[str, Any]) -> bytes:
    return (
        json.dumps(
            record,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def _entry_record(entry: S.BrainEntry) -> dict[str, Any]:
    return {
        "version": OUTBOX_SCHEMA_VERSION,
        "type": "entry",
        "entry": asdict(entry.normalized()),
    }


def _turn_record(
    user: str, assistant: str, source_session_id: str
) -> dict[str, Any]:
    return {
        "version": OUTBOX_SCHEMA_VERSION,
        "type": "turn",
        "user": user,
        "assistant": assistant,
        "source_session_id": source_session_id,
    }


def _write_raw_outbox(provider: NotionBrainProvider, contents: bytes) -> Path:
    path = _outbox(provider)
    with path.open("wb") as handle:
        handle.write(contents)
    return path


def _write_outbox(provider: NotionBrainProvider, *lines: bytes) -> Path:
    for line in lines:
        assert line.endswith(b"\n")
    return _write_raw_outbox(provider, b"".join(lines))


def _read_bytes(path: Path) -> bytes:
    with path.open("rb") as handle:
        return handle.read()


def _read_records(path: Path) -> list[dict[str, Any]]:
    with path.open("rb") as handle:
        return [json.loads(line) for line in handle]


def _start_captured(
    target: Callable[[], None], name: str
) -> tuple[threading.Thread, threading.Event, list[BaseException]]:
    """Run a helper without allowing BaseException to escape test reporting."""
    done = threading.Event()
    errors: list[BaseException] = []

    def invoke() -> None:
        try:
            target()
        except BaseException as exc:
            errors.append(exc)
        finally:
            done.set()

    thread = threading.Thread(target=invoke, daemon=True, name=name)
    thread.start()
    return thread, done, errors


def _join_threads(*threads: threading.Thread | None) -> None:
    seen: set[int] = set()
    alive: list[str] = []
    for thread in threads:
        if thread is None or id(thread) in seen:
            continue
        seen.add(id(thread))
        thread.join(timeout=_WAIT_TIMEOUT_SECONDS)
        if thread.is_alive():
            alive.append(thread.name)
    assert not alive, f"test cleanup could not stop threads: {alive}"


def _drain_and_join(
    provider: NotionBrainProvider, *threads: threading.Thread | None
) -> None:
    provider._drain_sync_queue()
    _join_threads(*threads, provider._sync_thread)


def test_worker_survives_custom_baseexception_and_exits_cleanly(
    tmp_path: Path,
) -> None:
    provider = _provider(tmp_path)
    later_work_ran = threading.Event()
    calls: list[str] = []

    def fail() -> None:
        raise _CustomTaskFailure("custom fatal task failure")

    def later_work() -> None:
        calls.append("later")
        later_work_ran.set()

    # Hold the lock while admitting both tasks so they exercise one worker loop.
    with provider._sync_lock:
        provider._sync_queue.put_nowait((fail, (), {}))
        provider._sync_queue.put_nowait((later_work, (), {}))
        worker = provider._ensure_sync_worker_locked()

    try:
        assert later_work_ran.wait(timeout=_WAIT_TIMEOUT_SECONDS)
        provider.on_session_end()

        assert calls == ["later"]
        assert provider._sync_unfinished_tasks() == 0
        worker.join(timeout=_WAIT_TIMEOUT_SECONDS)
        assert not worker.is_alive()
        assert provider._sync_thread is None
    finally:
        _drain_and_join(provider, worker)


@pytest.mark.parametrize("lifecycle_name", ["on_session_end", "shutdown"])
def test_dead_worker_with_unfinished_item_has_bounded_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    lifecycle_name: str,
) -> None:
    provider = _provider(tmp_path)
    monkeypatch.setattr(provider, "SYNC_DRAIN_TIMEOUT_SECONDS", 0.1)
    monkeypatch.setattr(provider, "SYNC_JOIN_TIMEOUT_SECONDS", 0.1)
    monkeypatch.setattr(provider, "SYNC_DRAIN_POLL_SECONDS", 0.005)
    later_work_ran = threading.Event()
    dead_worker_errors: list[BaseException] = []

    def later_work() -> None:
        later_work_ran.set()

    def die_without_draining() -> None:
        try:
            raise _CustomTaskFailure("worker died before taking queued work")
        except BaseException as exc:
            dead_worker_errors.append(exc)

    # The queue owns an unfinished item while its recorded thread really dies.
    with provider._sync_lock:
        provider._sync_queue.put_nowait((later_work, (), {}))
        dead_worker = threading.Thread(
            target=die_without_draining,
            daemon=True,
            name="sync-test-dead-worker",
        )
        provider._sync_thread = dead_worker
        dead_worker.start()

    dead_worker.join(timeout=_WAIT_TIMEOUT_SECONDS)
    assert not dead_worker.is_alive()
    assert len(dead_worker_errors) == 1
    assert isinstance(dead_worker_errors[0], _CustomTaskFailure)
    assert provider._sync_unfinished_tasks() == 1

    lifecycle_thread, lifecycle_done, lifecycle_errors = _start_captured(
        lambda: getattr(provider, lifecycle_name)(),
        f"sync-test-{lifecycle_name}",
    )
    try:
        assert lifecycle_done.wait(timeout=_WAIT_TIMEOUT_SECONDS)
        assert lifecycle_errors == []
        assert later_work_ran.wait(timeout=_WAIT_TIMEOUT_SECONDS)
        assert provider._sync_unfinished_tasks() == 0
        assert provider._sync_thread is None or not provider._sync_thread.is_alive()
    finally:
        _drain_and_join(provider, dead_worker, lifecycle_thread)


def test_full_tiny_queue_raises_backpressure_without_spill_or_inline_work(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    provider = _provider(tmp_path, session_id="full-queue-source")
    assert provider._sync_queue.maxsize == provider.SYNC_QUEUE_SIZE
    assert provider._sync_queue.maxsize > 0

    provider._sync_queue = queue.Queue(maxsize=1)
    blocker_started = threading.Event()
    release_blocker = threading.Event()
    classification_calls: list[tuple[str, str]] = []
    store_calls: list[S.BrainEntry] = []

    def blocker() -> None:
        blocker_started.set()
        release_blocker.wait(timeout=_WAIT_TIMEOUT_SECONDS)

    def unexpected_classification(user: str, assistant: str) -> list[S.BrainEntry]:
        classification_calls.append((user, assistant))
        raise AssertionError("full-queue admission classified synchronously")

    monkeypatch.setattr("notion_brain.extract.classify_turn", unexpected_classification)
    monkeypatch.setattr(provider, "_store_entry", store_calls.append)
    provider._sync_queue.put_nowait((blocker, (), {}))

    sync_thread, sync_done, sync_errors = _start_captured(
        lambda: provider.sync_turn("raw user", "raw assistant"),
        "sync-test-full-queue-admission",
    )
    worker: threading.Thread | None = None
    try:
        # The admitted blocker is still gated when backpressure reaches the caller.
        assert sync_done.wait(timeout=_WAIT_TIMEOUT_SECONDS)
        assert len(sync_errors) == 1
        assert isinstance(sync_errors[0], queue.Full)
        assert blocker_started.wait(timeout=_WAIT_TIMEOUT_SECONDS)
        worker = provider._sync_thread
        assert not release_blocker.is_set()
        assert not _outbox(provider).exists()
        assert classification_calls == []
        assert store_calls == []
    finally:
        release_blocker.set()
        _drain_and_join(provider, sync_thread, worker)

    assert not _outbox(provider).exists()
    assert classification_calls == []
    assert store_calls == []


def test_timed_out_lifecycle_keeps_one_worker_and_serializes_summary(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    provider = _provider(tmp_path, session_id="summary-source")
    provider.SYNC_DRAIN_TIMEOUT_SECONDS = 0.05
    provider.SYNC_JOIN_TIMEOUT_SECONDS = 0.05
    provider.SYNC_DRAIN_POLL_SECONDS = 0.005

    entries = {
        "first user": S.BrainEntry(domain="memory", title="first", content="one"),
        "second user": S.BrainEntry(domain="memory", title="second", content="two"),
    }
    monkeypatch.setattr(
        "notion_brain.extract.classify_turn",
        lambda user, _assistant: [entries[user]],
    )
    monkeypatch.setattr(provider, "_refresh_prefetch_after_sync", lambda: None)

    first_store_entered = threading.Event()
    release_first_store = threading.Event()
    all_writes_completed = threading.Event()
    state_lock = threading.Lock()
    stored_entries: list[S.BrainEntry] = []
    store_thread_ids: set[int] = set()
    active_stores = 0
    max_active_stores = 0

    def controlled_store(entry: S.BrainEntry) -> None:
        nonlocal active_stores, max_active_stores
        with state_lock:
            active_stores += 1
            max_active_stores = max(max_active_stores, active_stores)
            stored_entries.append(entry)
            store_thread_ids.add(threading.get_ident())
            call_number = len(stored_entries)
        try:
            if call_number == 1:
                first_store_entered.set()
                release_first_store.wait(timeout=_WAIT_TIMEOUT_SECONDS)
            if call_number == 3:
                all_writes_completed.set()
        finally:
            with state_lock:
                active_stores -= 1

    monkeypatch.setattr(provider, "_store_entry", controlled_store)

    real_ensure_worker = provider._ensure_sync_worker_locked
    started_workers: list[threading.Thread] = []

    def track_workers() -> threading.Thread:
        previous = provider._sync_thread
        worker = real_ensure_worker()
        if worker is not previous:
            started_workers.append(worker)
        return worker

    monkeypatch.setattr(provider, "_ensure_sync_worker_locked", track_workers)

    provider.sync_turn("first user", "first assistant")
    assert first_store_entered.wait(timeout=_WAIT_TIMEOUT_SECONDS)
    worker = provider._sync_thread
    assert worker is not None
    provider.sync_turn("second user", "second assistant")

    messages = [{"role": "user", "content": "summarize after accepted writes"}]
    lifecycle_thread, lifecycle_done, lifecycle_errors = _start_captured(
        lambda: provider.on_session_end(messages),
        "sync-test-timed-session-end",
    )
    worker_after_timeout: threading.Thread | None = None
    workers_after_timeout: list[threading.Thread] = []
    calls_before_release: list[str] = []
    writes_finished = False
    try:
        assert lifecycle_done.wait(timeout=_WAIT_TIMEOUT_SECONDS)
        worker_after_timeout = provider._sync_thread
        workers_after_timeout = list(started_workers)
        with state_lock:
            calls_before_release = [entry.title for entry in stored_entries]
            max_active_before_release = max_active_stores
    finally:
        release_first_store.set()
        writes_finished = all_writes_completed.wait(timeout=_WAIT_TIMEOUT_SECONDS)
        provider.SYNC_DRAIN_TIMEOUT_SECONDS = _WAIT_TIMEOUT_SECONDS
        provider.SYNC_JOIN_TIMEOUT_SECONDS = _WAIT_TIMEOUT_SECONDS
        _drain_and_join(provider, lifecycle_thread, worker)

    assert lifecycle_errors == []
    assert worker_after_timeout is worker
    assert workers_after_timeout == [worker]
    assert calls_before_release == ["first"]
    assert max_active_before_release == 1
    assert writes_finished
    assert [entry.title for entry in stored_entries] == [
        "first",
        "second",
        "Session summary",
    ]
    assert stored_entries[-1].source_session_id == "summary-source"
    assert max_active_stores == 1
    assert store_thread_ids == {worker.ident}
    assert started_workers == [worker]
    assert provider._sync_unfinished_tasks() == 0


@pytest.mark.parametrize("drain_successfully", [True, False])
def test_summary_outbox_fallback_requires_successful_older_work_drain(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    drain_successfully: bool,
) -> None:
    provider = _provider(tmp_path, session_id="summary-fallback-source")
    provider.SYNC_DRAIN_TIMEOUT_SECONDS = 0.05
    provider.SYNC_JOIN_TIMEOUT_SECONDS = 0.05
    provider.SYNC_DRAIN_POLL_SECONDS = 0.005
    monkeypatch.setattr(
        "notion_brain.extract.classify_turn",
        lambda *_args: [
            S.BrainEntry(domain="memory", title="older", content="accepted first")
        ],
    )
    monkeypatch.setattr(provider, "_refresh_prefetch_after_sync", lambda: None)

    older_store_entered = threading.Event()
    release_older_store = threading.Event()
    older_store_finished = threading.Event()
    stored: list[S.BrainEntry] = []

    def controlled_store(entry: S.BrainEntry) -> None:
        stored.append(entry)
        older_store_entered.set()
        release_older_store.wait(timeout=_WAIT_TIMEOUT_SECONDS)
        older_store_finished.set()

    monkeypatch.setattr(provider, "_store_entry", controlled_store)

    real_enqueue = provider._enqueue_sync_task
    summary_admission_attempted = threading.Event()

    def reject_only_summary(
        func: Any,
        args: tuple[Any, ...] = (),
        kwargs: dict[str, Any] | None = None,
    ) -> bool:
        if getattr(func, "__name__", "") == "_write_session_summary":
            summary_admission_attempted.set()
            return False
        return real_enqueue(func, args, kwargs)

    monkeypatch.setattr(provider, "_enqueue_sync_task", reject_only_summary)
    append_calls: list[tuple[S.BrainEntry, bool, int]] = []

    def record_summary_append(entry: S.BrainEntry) -> bool:
        append_calls.append(
            (
                entry,
                older_store_finished.is_set(),
                provider._sync_unfinished_tasks(),
            )
        )
        return True

    monkeypatch.setattr(provider, "_append_outbox_entry", record_summary_append)

    provider.sync_turn("older user", "older assistant")
    assert older_store_entered.wait(timeout=_WAIT_TIMEOUT_SECONDS)
    worker = provider._sync_thread
    messages = [{"role": "user", "content": "summary fallback"}]
    lifecycle_thread, lifecycle_done, lifecycle_errors = _start_captured(
        lambda: provider.on_session_end(messages),
        f"sync-test-summary-fallback-{drain_successfully}",
    )
    append_count_before_release: int | None = None
    try:
        assert summary_admission_attempted.wait(timeout=_WAIT_TIMEOUT_SECONDS)
        append_count_before_release = len(append_calls)
        if drain_successfully:
            release_older_store.set()
        assert lifecycle_done.wait(timeout=_WAIT_TIMEOUT_SECONDS)
    finally:
        release_older_store.set()
        provider.SYNC_DRAIN_TIMEOUT_SECONDS = _WAIT_TIMEOUT_SECONDS
        provider.SYNC_JOIN_TIMEOUT_SECONDS = _WAIT_TIMEOUT_SECONDS
        _drain_and_join(provider, lifecycle_thread, worker)

    assert append_count_before_release == 0
    assert [entry.title for entry in stored] == ["older"]
    if drain_successfully:
        assert lifecycle_errors == []
        assert len(append_calls) == 1
        summary, older_finished_before_append, pending_before_append = append_calls[0]
        assert summary.title == "Session summary"
        assert summary.source_session_id == "summary-fallback-source"
        assert older_finished_before_append
        assert pending_before_append == 0
    else:
        assert len(lifecycle_errors) == 1
        assert isinstance(lifecycle_errors[0], queue.Full)
        assert "summary" in str(lifecycle_errors[0]).lower()
        assert "not persisted" in str(lifecycle_errors[0]).lower()
        assert append_calls == []


def test_failed_store_outboxes_one_normalized_entry_and_attempts_second(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    provider = _provider(tmp_path, session_id="entry-source")
    first = S.BrainEntry(
        domain="unknown-domain",
        title="  First\n title  ",
        content="  first body  ",
        status="invalid-status",
        confidence="invalid-confidence",
        tags=[" One ", "one", "Two"],
    )
    second = S.BrainEntry(domain="memory", title="Second", content="second body")
    monkeypatch.setattr(
        "notion_brain.extract.classify_turn", lambda *_args: [first, second]
    )
    monkeypatch.setattr(provider, "_refresh_prefetch_after_sync", lambda: None)
    attempts: list[S.BrainEntry] = []

    def fail_first(entry: S.BrainEntry) -> None:
        attempts.append(entry)
        if len(attempts) == 1:
            raise RuntimeError("injected store failure")

    monkeypatch.setattr(provider, "_store_entry", fail_first)

    provider._process_sync_turn("user", "assistant")

    expected_first = S.BrainEntry(
        domain="memory",
        title="First title",
        content="first body",
        status="active",
        confidence="medium",
        tags=["One", "Two"],
        source_session_id="entry-source",
    ).normalized()
    expected_second = S.BrainEntry(
        domain="memory",
        title="Second",
        content="second body",
        source_session_id="entry-source",
    ).normalized()
    assert attempts == [expected_first, expected_second]
    assert _read_records(_outbox(provider)) == [_entry_record(expected_first)]


def test_classification_failure_appends_exact_redacted_raw_turn(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    provider = _provider(tmp_path, session_id="classification-source")

    def fail_classification(*_args: str) -> list[S.BrainEntry]:
        raise RuntimeError("injected classification failure")

    monkeypatch.setattr("notion_brain.extract.classify_turn", fail_classification)
    secret = "sk-proj-classificationsecretvalue"
    user = f"raw user {secret}"
    assistant = "raw assistant token=classification-secret"

    provider._process_sync_turn(user, assistant)

    expected = _turn_record(
        S.redact_secrets(user),
        S.redact_secrets(assistant),
        "classification-source",
    )
    assert _read_bytes(_outbox(provider)) == _record_line(expected)
    assert secret.encode("utf-8") not in _read_bytes(_outbox(provider))


def test_outbox_append_oserror_propagates_to_direct_sync_turn(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    provider = _provider(tmp_path)

    def fail_classification(*_args: str) -> list[S.BrainEntry]:
        raise RuntimeError("injected classification failure")

    def fail_open(*_args: Any, **_kwargs: Any) -> int:
        raise OSError("injected outbox open failure")

    monkeypatch.setattr("notion_brain.extract.classify_turn", fail_classification)
    monkeypatch.setattr("notion_brain.provider.os.open", fail_open)

    with pytest.raises(OSError, match="injected outbox open failure"):
        provider._process_sync_turn("user", "assistant")


def test_initialize_replays_entry_and_raw_turn_then_unlinks_outbox(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    provider = _provider(tmp_path)
    original_entry = S.BrainEntry(
        domain="memory",
        title="entry replay",
        content="entry body",
        source_session_id="entry-origin",
    )
    _write_outbox(
        provider,
        _record_line(_entry_record(original_entry)),
        _record_line(_turn_record("raw user", "raw assistant", "turn-origin")),
    )

    monkeypatch.setattr(
        bootstrap,
        "ensure_brain",
        lambda _home: {"parent_page_id": "parent", "db_memory": "memory-db"},
    )
    monkeypatch.setattr(bootstrap, "read_memory_from_disk", lambda _home: "")
    monkeypatch.setattr(bootstrap, "read_user_from_disk", lambda _home: "")
    monkeypatch.setattr(provider, "_dispatch_update_refresh", lambda: None)
    monkeypatch.setattr(provider, "_trigger_auto_disk_sync", lambda *_args: None)
    monkeypatch.setattr(provider, "_refresh_prefetch_after_sync", lambda: None)
    stored: list[S.BrainEntry] = []
    classifications: list[tuple[str, str]] = []

    def classify(user: str, assistant: str) -> list[S.BrainEntry]:
        classifications.append((user, assistant))
        return [S.BrainEntry(domain="memory", title="turn replay", content="turn body")]

    monkeypatch.setattr("notion_brain.extract.classify_turn", classify)
    monkeypatch.setattr(provider, "_store_entry", stored.append)
    worker: threading.Thread | None = None
    try:
        provider.initialize("new-session", hermes_home=str(tmp_path))
        worker = provider._sync_thread
        provider.on_session_end()

        assert classifications == [("raw user", "raw assistant")]
        assert [entry.title for entry in stored] == ["entry replay", "turn replay"]
        assert [entry.source_session_id for entry in stored] == [
            "entry-origin",
            "turn-origin",
        ]
        assert not _outbox(provider).exists()
    finally:
        _drain_and_join(provider, worker)


def test_append_to_unterminated_legacy_record_inserts_record_separator(
    tmp_path: Path,
) -> None:
    provider = _provider(tmp_path)
    legacy_entry = S.BrainEntry(
        domain="memory",
        title="legacy",
        content="unterminated legacy entry",
        source_session_id="legacy-origin",
    ).normalized()
    legacy_record = asdict(legacy_entry)
    legacy_raw = _record_line(legacy_record)[:-1]
    outbox = _write_raw_outbox(provider, legacy_raw)
    outbox.chmod(0o644)
    appended_entry = S.BrainEntry(
        domain="memory",
        title="appended",
        content="new entry",
        source_session_id="append-origin",
    )

    assert provider._append_outbox_entry(appended_entry)

    appended_record = _entry_record(appended_entry)
    assert _read_bytes(outbox) == (
        legacy_raw + b"\n" + _record_line(appended_record)
    )
    assert _read_records(outbox) == [legacy_record, appended_record]
    assert stat.S_IMODE(outbox.stat().st_mode) == 0o600


def test_partial_and_malformed_replay_preserves_only_failed_raw_records(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    provider = _provider(tmp_path)
    first = S.BrainEntry(domain="memory", title="first", content="first")
    failed = S.BrainEntry(domain="memory", title="failed", content="failed")
    last = S.BrainEntry(domain="memory", title="last", content="last")
    failed_raw = b"  " + _record_line(_entry_record(failed))
    malformed_raw = b'{"version":1,"type":"entry",broken}\n'
    outbox = _write_outbox(
        provider,
        _record_line(_entry_record(first)),
        failed_raw,
        malformed_raw,
        _record_line(_entry_record(last)),
    )
    stored: list[str] = []

    def store(entry: S.BrainEntry) -> None:
        if entry.title == "failed":
            raise RuntimeError("injected replay failure")
        stored.append(entry.title)

    monkeypatch.setattr(provider, "_store_entry", store)

    provider._replay_outbox()

    assert stored == ["first", "last"]
    assert _read_bytes(outbox) == failed_raw + malformed_raw


def test_append_while_replay_is_paused_survives_atomic_replacement(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    provider = _provider(tmp_path)
    original = S.BrainEntry(domain="memory", title="original", content="original")
    outbox = _write_outbox(provider, _record_line(_entry_record(original)))
    replay_paused = threading.Event()
    continue_replay = threading.Event()
    stored: list[S.BrainEntry] = []
    monkeypatch.setattr(provider, "_store_entry", stored.append)

    real_replay_record = provider._replay_outbox_record

    def pause_replay(raw_record: bytes) -> None:
        replay_paused.set()
        continue_replay.wait(timeout=_WAIT_TIMEOUT_SECONDS)
        real_replay_record(raw_record)

    monkeypatch.setattr(provider, "_replay_outbox_record", pause_replay)
    replay_thread, replay_done, replay_errors = _start_captured(
        provider._replay_outbox,
        "sync-test-paused-replay",
    )
    append_results: list[bool] = []
    append_thread: threading.Thread | None = None
    append_errors: list[BaseException] = []
    try:
        assert replay_paused.wait(timeout=_WAIT_TIMEOUT_SECONDS)
        append_thread, append_done, append_errors = _start_captured(
            lambda: append_results.append(
                provider._append_outbox_turn(
                    "new user", "new assistant", "append-origin"
                )
            ),
            "sync-test-concurrent-append",
        )
        assert append_done.wait(timeout=_WAIT_TIMEOUT_SECONDS)
        continue_replay.set()
        assert replay_done.wait(timeout=_WAIT_TIMEOUT_SECONDS)

        assert append_errors == []
        assert replay_errors == []
        assert append_results == [True]
        assert [entry.title for entry in stored] == ["original"]
        expected = _turn_record("new user", "new assistant", "append-origin")
        assert _read_bytes(outbox) == _record_line(expected)
    finally:
        continue_replay.set()
        _join_threads(replay_thread, append_thread)


def test_unterminated_survivor_and_concurrent_append_remain_separate_records(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    provider = _provider(tmp_path)
    survivor = S.BrainEntry(
        domain="memory",
        title="unterminated survivor",
        content="keep this record",
        source_session_id="survivor-origin",
    )
    survivor_record = _entry_record(survivor)
    survivor_raw = _record_line(survivor_record)[:-1]
    outbox = _write_raw_outbox(provider, survivor_raw)
    replay_paused = threading.Event()
    continue_replay = threading.Event()

    def fail_survivor(_entry: S.BrainEntry) -> None:
        raise RuntimeError("keep the unterminated record for another replay")

    monkeypatch.setattr(provider, "_store_entry", fail_survivor)
    real_replay_record = provider._replay_outbox_record

    def pause_replay(raw_record: bytes) -> None:
        replay_paused.set()
        continue_replay.wait(timeout=_WAIT_TIMEOUT_SECONDS)
        real_replay_record(raw_record)

    monkeypatch.setattr(provider, "_replay_outbox_record", pause_replay)
    replay_thread, replay_done, replay_errors = _start_captured(
        provider._replay_outbox,
        "sync-test-unterminated-survivor-replay",
    )
    append_results: list[bool] = []
    append_thread: threading.Thread | None = None
    append_errors: list[BaseException] = []
    try:
        assert replay_paused.wait(timeout=_WAIT_TIMEOUT_SECONDS)
        append_thread, append_done, append_errors = _start_captured(
            lambda: append_results.append(
                provider._append_outbox_turn(
                    "appended user", "appended assistant", "append-origin"
                )
            ),
            "sync-test-unterminated-survivor-append",
        )
        assert append_done.wait(timeout=_WAIT_TIMEOUT_SECONDS)
        continue_replay.set()
        assert replay_done.wait(timeout=_WAIT_TIMEOUT_SECONDS)

        appended_record = _turn_record(
            "appended user", "appended assistant", "append-origin"
        )
        assert append_errors == []
        assert replay_errors == []
        assert append_results == [True]
        assert _read_bytes(outbox) == (
            survivor_raw + b"\n" + _record_line(appended_record)
        )
        assert _read_records(outbox) == [survivor_record, appended_record]
    finally:
        continue_replay.set()
        _join_threads(replay_thread, append_thread)


def test_atomic_replacement_failure_preserves_original_and_removes_temps(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    provider = _provider(tmp_path)
    malformed_raw = b'{"version":1,"type":"entry",broken}\n'
    outbox = _write_outbox(provider, malformed_raw)
    original_bytes = _read_bytes(outbox)
    real_replace = os.replace
    replacement_attempts: list[tuple[Path, Path]] = []

    def fail_only_outbox_replace(source: Any, destination: Any) -> None:
        source_path = Path(source)
        destination_path = Path(destination)
        replacement_attempts.append((source_path, destination_path))
        if destination_path == outbox:
            raise OSError("injected outbox replacement failure")
        real_replace(source, destination)

    monkeypatch.setattr("notion_brain.provider.os.replace", fail_only_outbox_replace)

    with pytest.raises(OSError, match="injected outbox replacement failure"):
        provider._replay_outbox()

    assert replacement_attempts
    assert _read_bytes(outbox) == original_bytes
    assert list(tmp_path.glob(f"{OUTBOX_FILENAME}.*")) == []


class _BoundedBinaryReader:
    """Reject whole-file reads while delegating normal binary stream operations."""

    def __init__(self, stream: BinaryIO) -> None:
        self._stream = stream

    def __enter__(self) -> _BoundedBinaryReader:
        self._stream.__enter__()
        return self

    def __exit__(self, *args: Any) -> Any:
        return self._stream.__exit__(*args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)

    def __iter__(self) -> _BoundedBinaryReader:
        return self

    def __next__(self) -> bytes:
        line = self._stream.readline()
        if not line:
            raise StopIteration
        return line

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            raise AssertionError("outbox replay attempted a whole-file read")
        return self._stream.read(size)


def test_replay_streams_files_without_read_text_or_whole_file_reads(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    provider = _provider(tmp_path)
    entry = S.BrainEntry(domain="memory", title="streamed", content="streamed")
    malformed_raw = b'{"version":1,"type":"entry",broken}\n'
    outbox = _write_outbox(
        provider,
        _record_line(_entry_record(entry)),
        malformed_raw,
    )
    stored: list[str] = []
    monkeypatch.setattr(provider, "_store_entry", lambda item: stored.append(item.title))

    real_path_open = Path.open

    def guarded_open(path: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        stream = real_path_open(path, mode, *args, **kwargs)
        if "r" in mode and "b" in mode:
            return _BoundedBinaryReader(cast(BinaryIO, stream))
        return stream

    def forbidden_read(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("outbox replay used a whole-file Path helper")

    monkeypatch.setattr(Path, "open", guarded_open)
    monkeypatch.setattr(Path, "read_text", forbidden_read)
    monkeypatch.setattr(Path, "read_bytes", forbidden_read)

    provider._replay_outbox()

    assert stored == ["streamed"]
    with real_path_open(outbox, "rb") as handle:
        assert handle.read() == malformed_raw


def test_outbox_entry_redacts_nested_metadata_and_has_secure_schema(
    tmp_path: Path,
) -> None:
    provider = _provider(tmp_path)
    secret = "sk-ant-nestedmetadatasecret"
    entry = S.BrainEntry(
        domain="memory",
        title=f"Nested {secret}",
        content=f"Body {secret}",
        source_session_id="origin-11",
        metadata={
            "outer": {
                "credential": secret,
                secret: [f"prefix {secret}"],
            }
        },
    )

    assert provider._append_outbox_entry(entry)

    outbox = _outbox(provider)
    raw = _read_bytes(outbox)
    record = _read_records(outbox)[0]
    assert stat.S_IMODE(outbox.stat().st_mode) == 0o600
    assert record["version"] == OUTBOX_SCHEMA_VERSION
    assert record["type"] == "entry"
    assert record["entry"]["source_session_id"] == "origin-11"
    assert record["entry"]["title"] == "Nested [REDACTED_SECRET]"
    assert record["entry"]["content"] == "Body [REDACTED_SECRET]"
    assert record["entry"]["metadata"] == {
        "outer": {
            "credential": "[REDACTED_SECRET]",
            "[REDACTED_SECRET]": ["prefix [REDACTED_SECRET]"],
        }
    }
    assert secret.encode("utf-8") not in raw


def test_shutdown_before_initialize_is_safe() -> None:
    provider = NotionBrainProvider()

    provider.shutdown()

    assert provider._sync_thread is None
    assert provider._sync_unfinished_tasks() == 0
