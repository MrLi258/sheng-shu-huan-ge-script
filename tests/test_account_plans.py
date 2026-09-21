from shengshu_bot.workbench.account_documents import AccountPlanService
import pytest


def test_copying_same_global_plan_overwrites_snapshot_and_preserves_enabled(tmp_path):
    service = AccountPlanService(tmp_path / "accounts.yaml")
    source = {"id": "daily", "name": "Daily", "profile": {"routine": [{"task": "a"}]}}
    service.copy_global("one", source, "First")
    first = service.list("one")[0]
    service.save({**first, "enabled": True})
    source["profile"]["routine"][0]["task"] = "updated"
    service.copy_global("one", source, "Second")
    plans = service.list("one")
    assert len(plans) == 1
    assert plans[0]["id"] == first["id"] and plans[0]["name"] == "Second" and plans[0]["enabled"] is True
    assert plans[0]["profile"]["routine"][0]["task"] == "updated"
    plans[0]["profile"]["routine"][0]["task"] = "changed"
    assert source["profile"]["routine"][0]["task"] == "updated"


def test_fixed_rounds_is_limited_to_one_hundred(tmp_path):
    service = AccountPlanService(tmp_path / "accounts.yaml")
    source = {"id": "daily", "name": "Daily", "profile": {"routine": []}}
    with pytest.raises(ValueError):
        service.copy_global("one", source, "Too many", 101)
    service.copy_global("one", source, "Allowed", 100)
    assert service.list("one")[0]["fixed_rounds"] == 100


def test_bulk_copy_collapses_existing_duplicate_sources(tmp_path):
    service=AccountPlanService(tmp_path/"accounts.yaml");source={"id":"daily","name":"Renamed","profile":{"routine":[]}}
    raw={"schema_version":1,"plans":[{"id":"old","name":"Old","scope":"account","account_id":"one","source_id":"daily","profile":{},"enabled":True},{"id":"newer","name":"Also old","scope":"account","account_id":"one","source_id":"daily","profile":{},"enabled":False}]}
    service._save(raw);service.bulk_copy_global(["one"],source,"",2)
    plans=service.list("one")
    assert len(plans)==1 and plans[0]["id"]=="newer" and plans[0]["name"]=="Renamed" and plans[0]["enabled"] is True and plans[0]["fixed_rounds"]==2


def test_common_sources_and_bulk_enable_are_atomic(tmp_path):
    service = AccountPlanService(tmp_path / "accounts.yaml")
    daily = {"id": "daily", "name": "Daily", "profile": {"routine": []}}
    other = {"id": "other", "name": "Other", "profile": {"routine": []}}
    for account in ("one", "two"): service.copy_global(account, daily, "Daily")
    service.copy_global("one", other, "Other")
    assert service.common_source_ids(["one", "two"]) == ["daily"]
    service.bulk_enable(["one", "two"], "daily")
    assert all(next(p for p in service.list(a) if p["source_id"] == "daily")["enabled"] for a in ("one", "two"))
    before = service.load()["yaml_text"]
    with pytest.raises(ValueError, match="不存在"): service.bulk_enable(["one", "two"], "other")
    assert service.load()["yaml_text"] == before
    service.bulk_sync(["two"], service.list("one")[0])
    assert service.common_source_ids(["one", "two"]) == ["daily"]
