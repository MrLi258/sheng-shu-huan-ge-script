import os
import time
import yaml
import numpy as np

from fastapi.testclient import TestClient

from shengshu_bot.config import AppConfig
from shengshu_bot.runtime import RunMode
from shengshu_bot.device import FakeDevice
from shengshu_bot.workflow.executor import TaskContext
from shengshu_bot.vision import VisionEngine
from shengshu_bot.workbench.server import create_app
from shengshu_bot.workbench.documents import TaskDocumentService
from shengshu_bot.workbench.runs import _redact


def test_account_http_contract_redacts_secrets_and_checks_revision(tmp_path, monkeypatch):
    monkeypatch.setenv("SHENGSHU_ACCOUNT_KEY", "test-key")
    config = AppConfig("fake", "unused", 720, 1280, "fake.game", None, RunMode.DRY_RUN, .1, .9,
        tmp_path / "tasks", tmp_path / "logs", tmp_path / "failures", [], accounts_path=tmp_path / "accounts.yaml")
    with TestClient(create_app(config, token="test"), headers={"X-Workbench-Token": "test"}) as client:
        document = client.get("/api/v1/accounts").json()
        created = client.post("/api/v1/accounts", json={"source_revision": document["revision"], "id": "one", "name": "One", "username": "user", "password": "secret-value", "uuid": "uuid-one"})
        assert created.status_code == 200
        payload = client.get("/api/v1/accounts").json()
        assert "secret-value" not in str(payload) and "ciphertext" not in str(payload)
        stale = client.put("/api/v1/accounts/one", json={"source_revision": document["revision"], "name": "Old", "username": "user", "uuid": "uuid-one"})
        assert stale.status_code == 409


def test_account_plan_editor_isolated_from_global_template(tmp_path, monkeypatch):
    monkeypatch.setenv("SHENGSHU_ACCOUNT_KEY", "test-key")
    automation = tmp_path / "automation.yaml"
    automation.write_text(yaml.safe_dump({"schema_version": 2, "profiles": {"global": {"name": "Global", "mode": "once", "routine": []}}}), encoding="utf-8")
    config = AppConfig("fake", "unused", 720, 1280, "fake.game", None, RunMode.DRY_RUN, .1, .9,
        tmp_path / "tasks", tmp_path / "logs", tmp_path / "failures", [], accounts_path=tmp_path / "accounts.yaml", automation_path=automation)
    with TestClient(create_app(config, token="test"), headers={"X-Workbench-Token": "test"}) as client:
        revision = client.get("/api/v1/accounts").json()["revision"]
        assert client.post("/api/v1/accounts", json={"source_revision": revision, "id": "one", "name": "One", "username": "user", "password": "secret", "uuid": "uuid-one"}).status_code == 200
        copied = client.post("/api/v1/accounts/one/plans/copy", json={"profile_id": "global", "fixed_rounds": 3}).json()
        plan_id = next(item["id"] for item in copied["raw"]["plans"] if item.get("account_id") == "one")
        editor = client.get(f"/api/v1/accounts/one/plans/{plan_id}/editor")
        assert editor.status_code == 200 and plan_id in editor.json()["raw"]["profiles"]


def test_account_plans_can_be_enabled_in_bulk_with_revision(tmp_path, monkeypatch):
    monkeypatch.setenv("SHENGSHU_ACCOUNT_KEY", "test-key")
    automation=tmp_path/"automation.yaml";automation.write_text(yaml.safe_dump({"schema_version":2,"profiles":{"global":{"name":"Global","mode":"once","routine":[]}}}),encoding="utf-8")
    config=AppConfig("fake","unused",720,1280,"fake.game",None,RunMode.DRY_RUN,.1,.9,tmp_path/"tasks",tmp_path/"logs",tmp_path/"failures",[],accounts_path=tmp_path/"accounts.yaml",automation_path=automation)
    with TestClient(create_app(config,token="test"),headers={"X-Workbench-Token":"test"}) as client:
        revision=client.get("/api/v1/accounts").json()["revision"]
        for account in ("one","two"):
            created=client.post("/api/v1/accounts",json={"source_revision":revision,"id":account,"name":account,"username":account,"password":"secret","uuid":"uuid-"+account})
            assert created.status_code==200;revision=created.json()["revision"]
        for account in ("one","two"):assert client.post(f"/api/v1/accounts/{account}/plans/copy",json={"profile_id":"global"}).status_code==200
        raw=yaml.safe_load(automation.read_text(encoding="utf-8"));raw["profiles"]["global"]["name"]="Renamed";automation.write_text(yaml.safe_dump(raw),encoding="utf-8")
        common=client.get("/api/v1/accounts/plans/common?account_ids=one,two").json()
        assert common["items"][0]["name"]=="Renamed" and common["items"][0]["coverage"]==2 and common["items"][0]["missing_account_ids"]==[]
        enabled=client.post("/api/v1/accounts/plans/bulk-enable",json={"account_ids":["one","two"],"source_id":"global","source_revision":common["revision"]})
        assert enabled.status_code==200
        stale=client.post("/api/v1/accounts/plans/bulk-enable",json={"account_ids":["one","two"],"source_id":"global","source_revision":common["revision"]})
        assert stale.status_code==409

def test_lifecycle_preview_allows_structural_draft_but_marks_not_runnable(tmp_path):
    config = AppConfig("fake", "unused", 720, 1280, "fake.game", None, RunMode.DRY_RUN, .1, .9,
        tmp_path / "tasks", tmp_path / "logs", tmp_path / "failures", [], accounts_path=tmp_path / "accounts.yaml",
        account_lifecycle_path=tmp_path / "account-lifecycle.yaml")
    raw={"schema_version":2,"entry":"start","nodes":{"start":{"kind":"workflow","label":"起点","routes":{}}}}
    with TestClient(create_app(config, token="test"), headers={"X-Workbench-Token":"test"}) as client:
        result=client.post("/api/v1/account-lifecycle/preview",json={"yaml_text":yaml.safe_dump(raw,allow_unicode=True)})
        assert result.status_code==200
        body=result.json();assert body["runnable"] is False and body["preview_token"] and body["issues"] and "proposed" in body["diff"]
        saved=client.put("/api/v1/account-lifecycle",json={"source_revision":client.get("/api/v1/account-lifecycle").json()["revision"],"yaml_text":body["yaml_text"],"preview_token":body["preview_token"],"confirmed":True})
        assert saved.status_code==200


def test_lifecycle_preview_rejects_unknown_node_popup(tmp_path):
    config = AppConfig("fake", "unused", 720, 1280, "fake.game", None, RunMode.DRY_RUN, .1, .9,
        tmp_path / "tasks", tmp_path / "logs", tmp_path / "failures", [], accounts_path=tmp_path / "accounts.yaml",
        interrupts_path=tmp_path / "interrupts", account_lifecycle_path=tmp_path / "account-lifecycle.yaml")
    raw={"schema_version":2,"entry":"start","nodes":{"start":{"kind":"workflow","label":"起点","interrupts":["missing-popup"],"routes":{}}}}
    with TestClient(create_app(config, token="test"), headers={"X-Workbench-Token":"test"}) as client:
        body=client.post("/api/v1/account-lifecycle/preview",json={"yaml_text":yaml.safe_dump(raw)}).json()
        assert any(issue["code"]=="missing-popup" for issue in body["issues"])

def test_node_debug_uses_valid_selected_node_from_incomplete_draft(tmp_path):
    config = AppConfig("fake", "unused", 720, 1280, "fake.game", None, RunMode.DRY_RUN, .1, .9,
        tmp_path / "tasks", tmp_path / "logs", tmp_path / "failures", [], accounts_path=tmp_path / "accounts.yaml",
        account_lifecycle_path=tmp_path / "account-lifecycle.yaml")
    service=TaskDocumentService(config.tasks_path,config);service.create("life","生命周期测试")
    from shengshu_bot.accounts import AccountStore
    store=AccountStore(config.accounts_path);store.save({"id":"one","name":"一号"})
    raw={"schema_version":2,"entry":"step","nodes":{"step":{"kind":"workflow","task":"life","workflow":"main","routes":{}}}}
    context=lambda mode:TaskContext(FakeDevice([np.zeros((1280,720,3),np.uint8)]),VisionEngine(),mode,720,1280,.01,[],tmp_path/"failures")
    with TestClient(create_app(config, token="test", context_factory=context), headers={"X-Workbench-Token":"test"}) as client:
        preview=client.post("/api/v1/account-lifecycle/preview",json={"yaml_text":yaml.safe_dump(raw)}).json()
        response=client.post("/api/v1/account-lifecycle/runs",json={"mode":"node","preview_token":preview["preview_token"],"node_id":"step","account_id":"one","run_mode":"dry-run"})
        assert response.status_code==200
        run_id=response.json()["id"]
        for _ in range(20):
            state=client.get(f"/api/v1/runs/{run_id}").json()
            if state["status"] != "running":break
            time.sleep(.01)
        assert state["current_node_id"] == "step"
        assert state["lifecycle_trace"][-1]["route"] == "success"


def test_recursive_redaction_removes_secret_substrings():
    value={"error":"login failed for hidden-value","outputs":["hidden-value",False,0]}
    redacted=_redact(value,{"hidden-value"})
    assert "hidden-value" not in str(redacted)
    assert redacted["outputs"][1:] == [False,0]


def test_multi_account_pause_is_explicitly_unsupported(tmp_path):
    config = AppConfig("fake", "unused", 720, 1280, "fake.game", None, RunMode.DRY_RUN, .1, .9,
        tmp_path / "tasks", tmp_path / "logs", tmp_path / "failures", [], accounts_path=tmp_path / "accounts.yaml")
    context=lambda mode:TaskContext(FakeDevice([np.zeros((1280,720,3),np.uint8)]),VisionEngine(),mode,720,1280,.01,[],tmp_path/"failures")
    with TestClient(create_app(config, token="test", context_factory=context), headers={"X-Workbench-Token":"test"}) as client:
        response=client.post("/api/v1/account-daemon/pause")
        assert response.status_code==409
        assert "不支持可恢复暂停" in response.json()["message"]


def test_referenced_dynamic_field_cannot_be_deleted(tmp_path):
    lifecycle_path=tmp_path/"account-lifecycle.yaml"
    config = AppConfig("fake", "unused", 720, 1280, "fake.game", None, RunMode.DRY_RUN, .1, .9,
        tmp_path / "tasks", tmp_path / "logs", tmp_path / "failures", [], accounts_path=tmp_path / "accounts.yaml",account_lifecycle_path=lifecycle_path)
    with TestClient(create_app(config, token="test"), headers={"X-Workbench-Token":"test"}) as client:
        invalid=client.post("/api/v1/account-daemon/preflight",json={"account_failure_policy":"ignore"})
        assert invalid.status_code==400 and "account_failure_policy" in invalid.json()["message"]
        revision=client.get("/api/v1/account-fields").json()["revision"]
        assert client.post("/api/v1/account-fields",json={"source_revision":revision,"key":"character","label":"角色","type":"string"}).status_code==200
        lifecycle_path.write_text(yaml.safe_dump({"schema_version":2,"entry":"step","nodes":{"step":{"kind":"workflow","task":"life","workflow":"check","inputs":{"expected":{"account_field":"character"}},"routes":{}}}}),encoding="utf-8")
        revision=client.get("/api/v1/account-fields").json()["revision"]
        response=client.request("DELETE","/api/v1/account-fields/character",json={"source_revision":revision})
        assert response.status_code==409
        assert "切号工作流 check.expected" in response.json()["message"]


def test_account_daemon_start_rechecks_lifecycle_preflight(tmp_path):
    from shengshu_bot.accounts import AccountStore
    from shengshu_bot.workbench.account_documents import AccountPlanService
    lifecycle_path=tmp_path/"account-lifecycle.yaml";accounts_path=tmp_path/"accounts.yaml"
    config = AppConfig("fake", "unused", 720, 1280, "fake.game", None, RunMode.DRY_RUN, .1, .9,
        tmp_path / "tasks", tmp_path / "logs", tmp_path / "failures", [], accounts_path=accounts_path,account_lifecycle_path=lifecycle_path)
    AccountStore(accounts_path).save({"id":"one","name":"一号"})
    AccountPlanService(accounts_path).save({"id":"plan","name":"方案","scope":"account","account_id":"one","profile":{"mode":"once","routine":[],"scheduled":[],"random":[]},"fixed_rounds":1,"enabled":True})
    lifecycle_path.write_text(yaml.safe_dump({"schema_version":2,"entry":"gate","nodes":{
        "gate":{"kind":"identity-gate","task":"missing-task","workflow":"verify","output":"matched","routes":{"true":"plan","false":"fail"}},
        "plan":{"kind":"plan","routes":{"success":"exit"}},"exit":{"kind":"safe-exit","task":"missing-task","workflow":"logout","routes":{"success":"done"}},"done":{"kind":"done"},"fail":{"kind":"fail"}}}),encoding="utf-8")
    context=lambda mode:TaskContext(FakeDevice([np.zeros((1280,720,3),np.uint8)]),VisionEngine(),mode,720,1280,.01,[],tmp_path/"failures")
    with TestClient(create_app(config, token="test", context_factory=context), headers={"X-Workbench-Token":"test"}) as client:
        checked=client.post("/api/v1/account-daemon/preflight",json={"account_ids":["one"]})
        assert checked.status_code==200 and checked.json()["ok"] is False
        assert "missing-task" in str(checked.json()["accounts"][0]["errors"])
        started=client.post("/api/v1/account-daemon/start",json={"mode":"dry-run","account_ids":["one"]})
        assert started.status_code==400 and "预检未通过" in started.json()["message"]
