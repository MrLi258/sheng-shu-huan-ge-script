import pytest
from types import SimpleNamespace

from shengshu_bot.orchestration.account_config import account_inputs, parse_account_lifecycle


def lifecycle(identity_output="uuid"):
    binding = lambda workflow: {"task": "account", "workflow": workflow, "inputs": {}}
    return {"schema_version": 1, "login": binding("login"), "identity": {**binding("identity"), "output": identity_output}, "logout": binding("logout")}


def test_account_mapping_supports_safe_scalar_constants():
    parsed = parse_account_lifecycle({**lifecycle(), "login": {"task": "account", "workflow": "login", "inputs": {"user": "account.username", "password": "account.password", "server": "account.server", "constant": 3}}})
    assert account_inputs(parsed.login, {"username": "u", "password": "secret", "uuid": "id", "server": "s-9"}) == {"user": "u", "password": "secret", "server": "s-9", "constant": 3}


def test_identity_requires_declared_uuid_output():
    with pytest.raises(ValueError, match="identity.output"):
        parse_account_lifecycle(lifecycle(None))


def test_server_mapping_rejects_unconfigured_server():
    parsed = parse_account_lifecycle({**lifecycle(), "server": {"task": "account", "workflow": "server", "inputs": {"server": "account.server"}}})
    with pytest.raises(ValueError, match="所选区服"):
        account_inputs(parsed.server, {"username": "u", "password": "p", "uuid": "id", "server": ""})


def test_literal_mapping_preserves_false_and_zero():
    parsed = parse_account_lifecycle({**lifecycle(), "login": {"task": "account", "workflow": "login", "inputs": {"enabled": {"literal": False}, "retries": {"literal": 0}}}})
    assert account_inputs(parsed.login, {}) == {"enabled": False, "retries": 0}


def test_v2_requires_unambiguous_mapping_objects():
    raw={"schema_version":2,"entry":"step","nodes":{"step":{"kind":"workflow","inputs":{"user":"account.username"},"routes":{}}}}
    with pytest.raises(ValueError,match="account_field 或 literal"):
        parse_account_lifecycle(raw,validate_runtime=False)


def test_v2_node_preserves_popup_whitelist():
    raw={"schema_version":2,"entry":"step","nodes":{"step":{"kind":"workflow","task":"account","workflow":"login","interrupts":["notice","reward"],"routes":{}}}}
    parsed=parse_account_lifecycle(raw,validate_runtime=False)
    from shengshu_bot.orchestration.account_config import graph_binding
    assert graph_binding(parsed.graph["nodes"]["step"]).interrupts == ("notice","reward")


def test_lifecycle_workflow_installs_and_stops_popup_monitor(monkeypatch):
    from shengshu_bot.orchestration.popup_monitor import PopupMonitor
    from shengshu_bot.orchestration.popup_handler import NestedPopupHandler
    from shengshu_bot.workbench import runs
    events=[]
    monkeypatch.setattr(PopupMonitor,"start",lambda self:events.append(("start",self.enabled())))
    monkeypatch.setattr(PopupMonitor,"stop",lambda self:events.append("stop"))
    monkeypatch.setattr(NestedPopupHandler,"drain",lambda self,context:events.append("drain"))
    monkeypatch.setattr(runs.WorkflowExecutor,"run",lambda self,*args,**kwargs:"result")
    task=SimpleNamespace(workflows={"popup":SimpleNamespace(interface=None)})
    library=SimpleNamespace(validate=lambda *_:None,resolve=lambda _:task)
    context=SimpleNamespace(vision=object(),device=object(),interrupt_checkpoint="original")
    popup=SimpleNamespace(handler=task,task="popup",workflow="popup")
    assert runs._run_lifecycle_workflow(context,library,task,"main",{}, {"notice":popup},("notice",)) == "result"
    assert events == [("start",("notice",)),"drain","drain","stop"] and context.interrupt_checkpoint == "original"
