from shengshu_bot.orchestration.account_scheduler import AccountScheduler, AccountTarget, PlanResult
from types import SimpleNamespace
import pytest


def test_account_scheduler_is_serial_and_stops_on_logout_failure():
    calls = []
    targets = [AccountTarget("a", "u-a", "p-a"), AccountTarget("b", "u-b", "p-b")]
    scheduler = AccountScheduler(targets, inspect=lambda _: "login", login=lambda a: calls.append("login:" + a.id) or True,
        identify=lambda a: a.uuid, run_plan=lambda a, phase, rounds: calls.append("run:" + a.id) or True,
        logout=lambda a: calls.append("logout:" + a.id) or a.id == "a")
    scheduler.start(); assert scheduler.step(); assert not scheduler.step()
    assert calls == ["login:a", "run:a", "logout:a", "login:b", "run:b", "logout:b"]
    assert scheduler.status == "failed"


def test_completion_converges_one_account_before_switching_to_fixed_rounds():
    calls = []
    scenes = iter(["home", "home", "login", "login", "login"])
    scheduler = AccountScheduler([AccountTarget("a", "u", "p", 2)], inspect=lambda _: next(scenes),
        login=lambda _: True, identify=lambda _: "u", logout=lambda _: True,
        run_plan=lambda _a, phase, rounds: calls.append((phase, rounds)) or PlanResult(completion_done=len(calls) > 1), max_rounds=5)
    scheduler.start()
    while scheduler.step(): pass
    assert calls == [("completion", 1), ("completion", 1), ("fixed", 2)]
    assert scheduler.status == "completed"


def test_graph_completion_keeps_account_until_business_conditions_converge():
    calls = []
    remaining = {"a": 2, "b": 1}
    def run(account, phase, _rounds, _state):
        calls.append((account.id, phase))
        if phase == "completion":
            remaining[account.id] -= 1
            return PlanResult(completion_done=remaining[account.id] <= 0)
        return PlanResult()
    from shengshu_bot.orchestration.account_scheduler import GraphAccountScheduler
    scheduler = GraphAccountScheduler([AccountTarget("a", "", "p"), AccountTarget("b", "", "p")], run)
    scheduler.start()
    while scheduler.step():
        pass
    assert calls == [("a", "completion"), ("a", "completion"), ("b", "completion"), ("a", "fixed"), ("b", "fixed")]


def test_incomplete_plan_holds_before_safe_exit():
    from shengshu_bot.orchestration.account_config import run_lifecycle_graph
    from shengshu_bot.orchestration.account_scheduler import PlanResult
    graph = {"entry":"identity", "nodes": {
        "identity":{"kind":"identity-gate","task":"identity","workflow":"main","output":"ok","routes":{"true":"plan"}},
        "plan":{"kind":"plan","routes":{"success":"logout"}},
        "logout":{"kind":"safe-exit","task":"logout","workflow":"main","routes":{"success":"done"}},
        "done":{"kind":"done"},
    }}
    executed=[]
    result = run_lifecycle_graph(graph, {}, lambda binding, _credentials: executed.append(binding.task) or {"ok":True},
        lambda: PlanResult(completion_done=False), hold_after_incomplete_plan=True)
    assert not result.completion_done
    assert executed == ["identity"]


def test_daemon_decrypts_each_accounts_own_referenced_fields(monkeypatch):
    from shengshu_bot.runtime import RunMode
    from shengshu_bot.workbench import account_daemon as module

    calls=[]
    class Store:
        field_definitions={}
        def list(self):
            return [SimpleNamespace(id="one",uuid="",server="",enabled=True),SimpleNamespace(id="two",uuid="",server="",enabled=True)]
        def credentials(self,account_id,required):
            calls.append((account_id,required))
            if len(calls)==2:raise RuntimeError("stop-after-credentials")
            return {}
    plans=[
        {"id":"p1","account_id":"one","enabled":True,"fixed_rounds":1,"profile":{"inputs":{"x":{"account_field":"first_only"}}}},
        {"id":"p2","account_id":"two","enabled":True,"fixed_rounds":1,"profile":{"inputs":{"x":{"account_field":"second_only"}}}},
    ]
    monkeypatch.setattr(module,"load_account_lifecycle",lambda _path:SimpleNamespace(schema_version=2,graph={}))
    monkeypatch.setattr(module,"lifecycle_field_references",lambda _lifecycle:[])
    manager=module.AccountDaemonManager(SimpleNamespace(account_lifecycle_path="unused"),None,Store(),SimpleNamespace(list=lambda:plans),None)
    with pytest.raises(RuntimeError,match="stop-after-credentials"):
        manager.start(RunMode.DRY_RUN)
    assert calls==[("one",{"first_only"}),("two",{"second_only"})]


def test_multi_account_plan_only_loads_enabled_entries():
    from shengshu_bot.orchestration.config import enabled_entries
    entries=[SimpleNamespace(task="ready",enabled=True),SimpleNamespace(task="draft",enabled=False)]
    profile=SimpleNamespace(routine=entries,scheduled=(),random=())
    assert [entry.task for entry in enabled_entries(profile)] == ["ready"]


def test_multi_account_plan_passes_scene_recovery_attempts_to_runner(monkeypatch):
    import shengshu_bot.orchestration as orchestration
    from shengshu_bot.workbench import runs

    attempts = []

    class Runner:
        def __init__(self, _context, **kwargs):
            attempts.append(kwargs["recovery_attempts"])

    class Scheduler:
        def __init__(self, *args, **kwargs):
            pass

        def run_forever(self):
            return None

    monkeypatch.setattr(orchestration, "TaskRunner", Runner)
    monkeypatch.setattr(orchestration, "Scheduler", Scheduler)
    context = SimpleNamespace(preemption=SimpleNamespace())
    plan = {"id": "plan", "profile": {"mode": "once", "scene_recovery_attempts": 3}}

    runs._run_account_plan(context, SimpleNamespace(), {}, plan, 1)

    assert attempts == [3]


def test_enabled_profile_data_removes_disabled_drafts_and_sequence_references():
    from shengshu_bot.orchestration.config import enabled_profile_data,parse_automation_config
    raw={"mode":"once","routine":[{"task":"ready"},{"task":"Bad Draft","enabled":False}],"round_sequence":[{"tasks":["ready","Bad Draft"]}]}
    active=enabled_profile_data(raw)
    profile=parse_automation_config({"schema_version":2,"profiles":{"plan":active}}).profiles["plan"]
    assert [item.task for item in profile.routine] == ["ready"]
    assert profile.round_sequence == ({"tasks":("ready",),"repeat":1},)


def test_task_failure_policy_defaults_and_validates_all_entry_types():
    from shengshu_bot.orchestration.config import AutomationConfigError,parse_automation_config
    raw={"schema_version":2,"profiles":{"plan":{"mode":"continuous","routine":[{"task":"a"}],"scheduled":[{"id":"slot","task":"b","windows":[{"start":"01:00","end":"02:00"}],"failure_policy":"stop-account"}],"random":[{"task":"c","anchor_template":"anchor"}]}}}
    profile=parse_automation_config(raw).profiles["plan"]
    assert profile.routine[0].failure_policy=="skip-round"
    assert profile.scheduled[0].failure_policy=="stop-account"
    assert profile.random[0].failure_policy=="skip-round"
    raw["profiles"]["plan"]["routine"][0]["failure_policy"]="ignore-forever"
    with pytest.raises(AutomationConfigError,match="failure_policy"):
        parse_automation_config(raw)


def test_scheduler_stop_account_policy_stops_before_following_task():
    from shengshu_bot.orchestration import RuntimeArbiter,Scheduler
    from shengshu_bot.orchestration.config import parse_automation_config
    from shengshu_bot.runtime import PreemptionToken,TaskResult,TaskStatus
    profile=parse_automation_config({"schema_version":2,"profiles":{"plan":{"mode":"once","routine":[{"task":"a","failure_policy":"stop-account"},{"task":"b"}],"round_sequence":[{"tasks":["a","b"]}]}}}).profiles["plan"]
    seen=[]
    scheduler=Scheduler(profile,lambda task,_deadline:seen.append(task) or TaskResult(TaskStatus.FAILED,"bad"),RuntimeArbiter(PreemptionToken()))
    scheduler.run_forever()
    assert seen==["a"]


def test_graph_scheduler_continues_failed_account_and_finishes_with_errors():
    from shengshu_bot.orchestration.account_scheduler import GraphAccountScheduler
    calls=[]
    def run(account,phase,_rounds,_state):
        calls.append((account.id,phase))
        return PlanResult(account.id!="a",True,[],"business failed" if account.id=="a" else "")
    scheduler=GraphAccountScheduler([AccountTarget("a","","p"),AccountTarget("b","","p")],run,"continue-after-safe-exit")
    scheduler.start()
    while scheduler.step():pass
    assert calls==[("a","completion"),("b","completion"),("b","fixed")]
    assert scheduler.status=="completed_with_errors"
    assert scheduler.states["a"].phase=="failed"


def test_lifecycle_plan_failure_can_reach_safe_exit_before_returning():
    from shengshu_bot.orchestration.account_config import run_lifecycle_graph
    graph={"entry":"identity","nodes":{"identity":{"kind":"identity-gate","task":"identity","workflow":"main","output":"ok","routes":{"true":"plan"}},"plan":{"kind":"plan","routes":{"success":"exit"}},"exit":{"kind":"safe-exit","task":"logout","workflow":"main","routes":{"success":"done"}},"done":{"kind":"done"}}}
    executed=[]
    result=run_lifecycle_graph(graph,{},lambda binding,_credentials:executed.append(binding.task) or ({"ok":True} if binding.output=="ok" else {}),lambda:PlanResult(False,False,[],"business failed"),continue_after_plan_failure=True)
    assert not result.ok and len(executed)==2


def test_account_plan_runs_exact_custom_round_count(monkeypatch):
    import shengshu_bot.orchestration as orchestration
    from shengshu_bot.workbench.runs import _run_account_plan
    calls=[]
    class Scheduler:
        def __init__(self,*_args,**_kwargs):calls.append("created")
        def run_forever(self):calls.append("run")
    monkeypatch.setattr(orchestration,"Scheduler",Scheduler)
    monkeypatch.setattr(orchestration,"TaskRunner",lambda _context, **_kwargs:object())
    monkeypatch.setattr(orchestration,"RuntimeArbiter",lambda _preemption:object())
    task=SimpleNamespace(id="ready",name="Ready",variables={})
    library=SimpleNamespace(resolve=lambda _task:task)
    context=SimpleNamespace(preemption=object())
    result=_run_account_plan(context,library,{}, {"id":"plan","profile":{"mode":"once","routine":[{"task":"ready"}]}},3)
    assert calls == ["created","run"]*3
    assert result.ok and result.completion_done


def test_account_plan_skip_round_retries_failed_task_next_round(monkeypatch):
    import shengshu_bot.orchestration as orchestration
    from shengshu_bot.runtime import PreemptionToken,TaskResult,TaskStatus
    from shengshu_bot.workbench.runs import _run_account_plan
    calls=[]
    class Runner:
        def __init__(self,_context,**_kwargs):pass
        def run(self,task,*_args,**_kwargs):
            calls.append(task.id)
            return TaskResult(TaskStatus.FAILED,"retry") if task.id=="a" and calls.count("a")==1 else TaskResult(TaskStatus.SUCCESS,"ok")
    monkeypatch.setattr(orchestration,"TaskRunner",Runner)
    tasks={task:SimpleNamespace(id=task,name=task,variables={}) for task in ("a","b")}
    context=SimpleNamespace(preemption=PreemptionToken())
    plan={"id":"plan","profile":{"mode":"once","default_retry_seconds":30,"routine":[{"task":"a"},{"task":"b"}],"round_sequence":[{"tasks":["a","b"]}]}}
    result=_run_account_plan(context,SimpleNamespace(resolve=lambda task:tasks[task]),{},plan,2)
    assert calls==["a","b","a","b"]
    assert result.ok


def test_lifecycle_debug_queue_continues_after_incomplete_plan(monkeypatch):
    import shengshu_bot.orchestration.account_config as account_config
    import shengshu_bot.workbench.runs as runs_module
    from shengshu_bot.workbench.runs import RunManager
    calls=[]
    def graph(_graph,_credentials,_execute,run_plan,**callbacks):
        context.event_sink.publish("screenshot",image="screen-"+_credentials["id"])
        callbacks["on_node"]("plan","plan",0);result=run_plan();callbacks["on_node_after"]("plan","plan",0,"success");return result
    def plan(_context,_library,_definitions,item,rounds,on_progress):
        calls.append((item["id"],rounds));on_progress(rounds,SimpleNamespace(tasks=[],current_task=None))
        return PlanResult(True,item["id"]!="p1",[])
    monkeypatch.setattr(account_config,"run_lifecycle_graph",graph)
    monkeypatch.setattr(runs_module,"_run_account_plan",plan)
    class Lease:
        def acquire(self,_owner):pass
        def release(self,_owner):pass
    context=SimpleNamespace(preemption=SimpleNamespace(request=lambda *_:None))
    manager=RunManager("unused",lambda _mode:context,lease=Lease())
    accounts=[{"account_id":"a","account_name":"A","credentials":{"id":"a"},"plan":{"id":"p1"}},{"account_id":"c","account_name":"C","credentials":{"id":"c"},"plan":{"id":"p2"}}]
    session=manager.start_lifecycle({},accounts,include_plan=True,plan_rounds=3,breakpoints={"login"},action_breakpoints={"click-1"},library=SimpleNamespace(documents={}),definitions={})
    session.thread.join(2)
    assert session.status == "completed" and session.account_ids == ["a","c"]
    assert session.lifecycle_breakpoints == {"login"} and session.controller.breakpoints == {"click-1"}
    assert calls == [("p1",3),("p2",3)]
    assert session.account_runs[0]["warnings"] and session.account_runs[1]["status"] == "completed"
    assert session.account_runs[0]["debug_snapshot"]["events"][-1]["payload"]["account_id"] == "a"
    assert session.account_runs[1]["debug_snapshot"]["events"][-1]["payload"]["account_id"] == "c"
    assert session.account_runs[0]["debug_snapshot"]["latest"]["screenshot"]["image"] == "screen-a"
    assert session.account_runs[1]["debug_snapshot"]["latest"]["screenshot"]["image"] == "screen-c"


def test_popup_workflow_document_is_added_to_debug_session(monkeypatch):
    from pathlib import Path
    from shengshu_bot.workbench.popup_documents import PopupDocumentService
    from shengshu_bot.workbench.runs import RunManager
    document=SimpleNamespace(raw={"id":"notice-popup"},layout={"nodes":{}},revision="r1")
    monkeypatch.setattr(PopupDocumentService,"load",lambda _self,_id:document)
    manager=RunManager(Path("tasks"),lambda:None,config=SimpleNamespace(interrupts_path=Path("popups")))
    library=SimpleNamespace(documents={},resolve=lambda _task:None)
    definitions={"notice":SimpleNamespace(handler=SimpleNamespace(id="notice-popup"),task=None)}
    manager._register_popup_documents(library,definitions,{"notice"})
    assert library.documents["notice-popup"] == {"raw":document.raw,"layout":document.layout,"revision":"r1"}


def test_lifecycle_debug_queue_stops_after_real_failure(monkeypatch):
    import shengshu_bot.orchestration.account_config as account_config
    from shengshu_bot.workbench.runs import RunManager
    calls=[]
    def graph(_graph,_credentials,_execute,_run_plan,**_callbacks):
        calls.append(_credentials["id"])
        raise RuntimeError("device action failed")
    monkeypatch.setattr(account_config,"run_lifecycle_graph",graph)
    class Lease:
        def acquire(self,_owner):pass
        def release(self,_owner):pass
    context=SimpleNamespace(preemption=SimpleNamespace(request=lambda *_:None))
    manager=RunManager("unused",lambda _mode:context,lease=Lease())
    accounts=[{"account_id":"a","credentials":{"id":"a"}},{"account_id":"c","credentials":{"id":"c"}}]
    session=manager.start_lifecycle({},accounts,library=SimpleNamespace(documents={}),definitions={})
    session.thread.join(2)
    assert calls == ["a"] and session.status == "failed"
    assert [item["status"] for item in session.account_runs] == ["failed","skipped"]


def test_lifecycle_debug_continues_only_returned_plan_failure(monkeypatch):
    import shengshu_bot.orchestration.account_config as account_config
    from shengshu_bot.workbench.runs import RunManager
    calls=[]
    def graph(_graph,credentials,_execute,_run_plan,**options):
        calls.append((credentials["id"],options["continue_after_plan_failure"]))
        return PlanResult(credentials["id"]!="a",True,[],"business failed" if credentials["id"]=="a" else "")
    monkeypatch.setattr(account_config,"run_lifecycle_graph",graph)
    class Lease:
        def acquire(self,_owner):pass
        def release(self,_owner):pass
    context=SimpleNamespace(preemption=SimpleNamespace(request=lambda *_:None))
    manager=RunManager("unused",lambda _mode:context,lease=Lease())
    accounts=[{"account_id":"a","credentials":{"id":"a"}},{"account_id":"b","credentials":{"id":"b"}}]
    session=manager.start_lifecycle({},accounts,account_failure_policy="continue-after-safe-exit",library=SimpleNamespace(documents={}),definitions={})
    session.thread.join(2)
    assert calls==[("a",True),("b",True)]
    assert session.status=="completed_with_errors"
    assert [item["status"] for item in session.account_runs]==["failed","completed"]


def test_lifecycle_debug_queue_stops_after_real_failure(monkeypatch):
    import shengshu_bot.orchestration.account_config as account_config
    from shengshu_bot.workbench.runs import RunManager
    calls=[]
    def graph(_graph,_credentials,_execute,_run_plan,**_callbacks):
        calls.append("run")
        raise RuntimeError("device failed")
    monkeypatch.setattr(account_config,"run_lifecycle_graph",graph)
    class Lease:
        def acquire(self,_owner):pass
        def release(self,_owner):pass
    context=SimpleNamespace(preemption=SimpleNamespace(request=lambda *_:None))
    manager=RunManager("unused",lambda _mode:context,lease=Lease())
    accounts=[{"account_id":"a","credentials":{}},{"account_id":"c","credentials":{}}]
    session=manager.start_lifecycle({},accounts,library=SimpleNamespace(documents={}),definitions={})
    session.thread.join(2)
    assert calls == ["run"] and session.status == "failed"
    assert [item["status"] for item in session.account_runs] == ["failed","skipped"]
