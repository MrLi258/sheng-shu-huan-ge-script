from __future__ import annotations

import hashlib
import json
import os
import time
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from threading import RLock
from typing import Any


def _jsonable(value: Any) -> bool:
    try:
        json.dumps(value, ensure_ascii=False)
        return True
    except (TypeError, ValueError):
        return False


class DailyCompletionStore:
    """Small, atomic, local checkpoint store for multi-account completion state."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = RLock()
        self._date = date.today().isoformat()
        self._entries: dict[str, dict[str, Any]] = {}
        self._load()

    @staticmethod
    def key(account_id: str, plan_id: str, task_id: str) -> str:
        return json.dumps([str(account_id), str(plan_id), str(task_id)], ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def fingerprint(value: Any) -> str:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if raw.get("date") != self._date or not isinstance(raw.get("entries"), dict):
                return
            self._entries = {str(key): value for key, value in raw["entries"].items() if isinstance(value, dict)}
        except (OSError, ValueError, TypeError, AttributeError):
            self._entries = {}

    def get(self, key: str, fingerprint: str) -> dict[str, Any] | None:
        with self._lock:
            self._refresh_date()
            value = self._entries.get(key)
            return dict(value) if value and value.get("fingerprint") == fingerprint else None

    def put(self, key: str, value: dict[str, Any]) -> None:
        with self._lock:
            self._refresh_date()
            self._entries[key] = value
            self._flush()

    def prune(self, keys: set[str]) -> None:
        with self._lock:
            self._refresh_date()
            self._entries = {key: value for key, value in self._entries.items() if key in keys}
            self._flush()

    def prune_accounts(self, account_ids: set[str], keys: set[str]) -> None:
        with self._lock:
            self._refresh_date()
            kept = {}
            for key, value in self._entries.items():
                try:
                    account_id = json.loads(key)[0]
                except (ValueError, TypeError, IndexError):
                    continue
                if account_id not in account_ids or key in keys:
                    kept[key] = value
            self._entries = kept
            self._flush()

    def _refresh_date(self) -> None:
        today = date.today().isoformat()
        if today != self._date:
            self._date, self._entries = today, {}

    def _flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"schema_version": 1, "date": self._date, "entries": self._entries}
        temp = self.path.with_name("." + self.path.name + ".tmp")
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        with self._writer_lock():
            with temp.open("w", encoding="utf-8", newline="") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            deadline = time.monotonic() + 8.0
            while True:
                try:
                    os.replace(temp, self.path)
                    return
                except PermissionError:
                    if time.monotonic() >= deadline:
                        # Preserve the exception: callers intentionally pause the run
                        # when a checkpoint cannot be made durable.
                        raise
                    time.sleep(0.05)

    @contextmanager
    def _writer_lock(self):
        """Serialize writers across store instances/processes, like SQLite's busy lock."""
        lock_path = self.path.with_name("." + self.path.name + ".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("a+b") as stream:
            if stream.tell() == 0 and stream.seek(0, os.SEEK_END) == 0:
                stream.write(b"0")
                stream.flush()
            deadline = time.monotonic() + 8.0
            while True:
                try:
                    stream.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except (BlockingIOError, OSError):
                    if time.monotonic() >= deadline:
                        raise PermissionError(f"无法获得检查点写锁: {lock_path}")
                    time.sleep(0.05)
            try:
                yield
            finally:
                if os.name == "nt":
                    import msvcrt
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def condition_fingerprint(account_id: str, plan_id: str, task: Any, entry: Any, condition: str | None, metric: Any) -> str:
    from ..workflow.expressions import ExpressionEvaluator

    names = ExpressionEvaluator.variable_names(condition)
    variables = {}
    for name in sorted(names):
        definition = task.variables.get(name)
        if definition is not None:
            variables[name] = {"type": definition.type.value, "default": definition.default,
                               "static": definition.static, "has_default": definition.has_default}
    identity = {"account": account_id, "plan": plan_id, "task": task.id,
                "kind": type(entry).__name__, "schedule": getattr(entry, "id", None),
                "condition": condition, "metric": metric, "variables": variables}
    return DailyCompletionStore.fingerprint(identity)


def checkpoint_from_state(state: Any, entry: Any, fingerprint: str) -> dict[str, Any]:
    from ..workflow.expressions import ExpressionEvaluator

    current = state.get(entry.task)
    if current is None:
        return {"fingerprint": fingerprint, "task_id": entry.task, "completed": False, "variables": {}}
    names = ExpressionEvaluator.variable_names(entry.complete_when)
    variables = {item.name: item.value for item in state.snapshot().variables if item.task_id == entry.task and item.name in names and item.initialized and _jsonable(item.value)}
    return {"fingerprint": fingerprint, "task_id": entry.task,
            "complete_when": entry.complete_when, "condition_state": current.condition_state,
            "completion_source": current.completion_source,
            "completed": current.status.value == "completed", "variables": variables}
