import pytest
from shengshu_bot.accounts import AccountStore


def test_account_store_redacts_and_rejects_duplicate_uuid(tmp_path, monkeypatch):
    monkeypatch.setenv("SHENGSHU_ACCOUNT_KEY", "test-key")
    store = AccountStore(tmp_path / "accounts.yaml")
    first = store.save({"id": "one", "name": "一号", "username": "u1", "password": "p1", "uuid": "uuid-1"})
    assert first.public()["has_password"] and "password" not in first.public()
    with pytest.raises(ValueError, match="UUID"):
        store.save({"id": "two", "name": "二号", "username": "u2", "password": "p2", "uuid": "uuid-1"})
    assert "p1" not in (tmp_path / "accounts.yaml").read_text(encoding="utf-8")


def test_account_store_preserves_password_when_omitted(tmp_path, monkeypatch):
    monkeypatch.setenv("SHENGSHU_ACCOUNT_KEY", "test-key")
    store = AccountStore(tmp_path / "accounts.yaml")
    store.save({"id": "one", "name": "一号", "username": "u1", "password": "p1", "uuid": "uuid-1"})
    store.save({"name": "改名", "username": "u1", "uuid": "uuid-1"}, "one")
    assert store.credentials("one")["password"] == "p1"


def test_account_store_round_trips_selected_server(tmp_path, monkeypatch):
    monkeypatch.setenv("SHENGSHU_ACCOUNT_KEY", "test-key")
    store = AccountStore(tmp_path / "accounts.yaml")
    item = store.save({"id": "one", "name": "一号", "username": "u1", "password": "p1", "uuid": "uuid-1", "server": "s-9"})
    assert item.public()["server"] == "s-9"
    assert store.credentials("one")["server"] == "s-9"
