from types import SimpleNamespace

from shengshu_bot.orchestration.daily_state import DailyCompletionStore, condition_fingerprint


def test_daily_store_round_trips_and_isolates_keys(tmp_path):
    store = DailyCompletionStore(tmp_path / "state.json")
    key = store.key("one", "plan", "task")
    store.put(key, {"fingerprint": "fp", "completed": False, "variables": {"count": 2}})
    reopened = DailyCompletionStore(tmp_path / "state.json")
    assert reopened.get(key, "fp")["variables"] == {"count": 2}
    assert reopened.get(store.key("two", "plan", "task"), "fp") is None
    assert reopened.get(key, "changed") is None


def test_daily_store_ignores_other_dates(tmp_path):
    path = tmp_path / "state.json"
    path.write_text('{"schema_version":1,"date":"1900-01-01","entries":{"x":{}}}', encoding="utf-8")
    assert DailyCompletionStore(path).get("x", "fp") is None


def test_condition_fingerprint_changes_with_condition_variable_definition():
    task = SimpleNamespace(id="task", variables={"count": SimpleNamespace(type=SimpleNamespace(value="integer"), default=0, static=True, has_default=True)})
    entry = SimpleNamespace(task="task", complete_when="count >= 2", id=None)
    first = condition_fingerprint("one", "plan", task, entry, entry.complete_when, None)
    task.variables["count"].default = 1
    second = condition_fingerprint("one", "plan", task, entry, entry.complete_when, None)
    assert first != second


def test_daily_store_retries_transient_windows_replace_failure(tmp_path, monkeypatch):
    import os

    store = DailyCompletionStore(tmp_path / "state.json")
    real_replace = os.replace
    attempts = {"count": 0}

    def flaky_replace(source, target):
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise PermissionError(5, "拒绝访问")
        return real_replace(source, target)

    monkeypatch.setattr(os, "replace", flaky_replace)
    store.put("key", {"fingerprint": "fp"})
    assert attempts["count"] == 3
