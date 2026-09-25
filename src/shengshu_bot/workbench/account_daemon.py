from __future__ import annotations

import threading
from pathlib import Path

from ..orchestration.account_config import account_fields_in, account_inputs, load_account_lifecycle, lifecycle_field_references, run_lifecycle_graph
from ..orchestration.account_scheduler import AccountScheduler, GraphAccountScheduler, AccountTarget, PlanResult
from ..runtime import RunMode, TaskStatus
from .debug import RuntimeEventSink
from .runs import _RedactingSink, _run_account_plan, _run_lifecycle_workflow
from ..orchestration.daily_state import DailyCompletionStore


class AccountDaemonManager:
    """One-device account coordinator using the existing workflow and task runners."""
    def __init__(self, config, context_factory, account_store, plan_service, lease):
        self.config, self.context_factory = config, context_factory
        self.account_store, self.plan_service, self.lease = account_store, plan_service, lease
        self.scheduler = self.thread = self.context = None
        self.sink = RuntimeEventSink()
        self.status, self.error, self.account_failure_policy = "stopped", "", "stop-all"
        self.completion_store = DailyCompletionStore(Path(getattr(config, "accounts_path", "config/accounts.yaml")).with_name("account-completion-state.json"))

    def start(self, mode: RunMode, account_ids=None, account_failure_policy="stop-all"):
        if self.thread and self.thread.is_alive(): raise RuntimeError("多账号调度已经运行")
        if account_failure_policy not in {"stop-all","continue-after-safe-exit"}:raise ValueError("account_failure_policy 必须为 stop-all 或 continue-after-safe-exit")
        self.account_failure_policy=account_failure_policy
        accounts = [a for a in self.account_store.list() if a.enabled and (not account_ids or a.id in account_ids)]
        plans = self.plan_service.list()
        lifecycle = load_account_lifecycle(self.config.account_lifecycle_path)
        lifecycle_fields = {field for field,_,_ in lifecycle_field_references(lifecycle)}
        targets, required_by_account = [], {}
        for account in accounts:
            plan = next((p for p in plans if p.get("account_id") == account.id and p.get("enabled")), None)
            if plan:
                required_by_account[account.id] = lifecycle_fields | account_fields_in(plan.get("profile") or {})
                targets.append(AccountTarget(account.id, account.uuid, plan["id"], int(plan.get("fixed_rounds", 1)), account.server))
        if not targets: raise ValueError("没有启用且已绑定方案的账号")
        credentials = {target.id: self.account_store.credentials(target.id,required_by_account[target.id]) for target in targets}
        secrets={value for account_values in credentials.values() for key,value in account_values.items()
                 if key in self.account_store.field_definitions and self.account_store.field_definitions[key].get("secret") and value is not None}
        self.context = self.context_factory(mode)
        self.context.event_sink = _RedactingSink(self.sink, secrets)
        # 帧源：按 config 预建（stream 常驻帧流，断流自动降级 on-demand）；
        # 否则 _with_popup_handler 只会兜底为纯 on-demand，多账号不享受帧流加速（spec008）
        if getattr(self.context, "frame_source", None) is None:
            from ..frame import build_frame_source
            self.context.frame_source = build_frame_source(
                self.context.device, frame_mode=self.config.frame_source,
                adb_path=self.config.adb_path, serial=self.config.serial,
                width=self.config.width, height=self.config.height,
                assets_dir=self.config.stream_assets_path,
                event_sink=getattr(self.context, "event_sink", None),
                allow_fallback=self.config.allow_runtime_fallback)
        # 触控后端事件接入：后端在设备构建阶段创建，此时事件通道才就绪
        from ..cli import bind_device_events
        bind_device_events(self.context.device, getattr(self.context, "event_sink", None))
        from ..scenes import SceneLoader, SceneRecognizer
        from ..orchestration.interrupts import load_interrupts
        from ..workflow.library import WorkflowLibrary
        scenes = SceneLoader().load(self.config.scenes_path); library = WorkflowLibrary.from_config(self.config)
        popup_definitions = load_interrupts(self.config.interrupts_path)
        self.context.scene_matcher = SceneRecognizer(self.context.vision, scenes, ocr_service=self.context.ocr_service); self.context.workflow_library = library
        from ..orchestration import RuntimeStateStore
        plan_states={target.id:RuntimeStateStore() for target in targets}
        completion_plan_started=set()

        def execute(target, binding):
            if binding is None: return None
            task = library.resolve(binding.task); library.validate(task, binding.workflow)
            result = _run_lifecycle_workflow(self.context, library, task, binding.workflow, account_inputs(binding, credentials[target.id]), popup_definitions, binding.interrupts)
            if result.status not in {TaskStatus.SUCCESS, TaskStatus.COMPLETED, TaskStatus.ALREADY_DONE}: raise RuntimeError(result.message)
            return result.outputs
        def inspect(_target):
            observation = self.context.scene_matcher.recognize(self.context.screenshot())
            if observation.ambiguous or not observation.primary: return "unknown"
            scene = scenes.scenes[observation.primary]
            if observation.primary == "scene.home" or getattr(scene, "home", False): return "home"
            if observation.primary == lifecycle.login_scene: return "login"
            if observation.primary == lifecycle.server_scene: return "server"
            return "unknown"
        def identify(target):
            outputs = execute(target, lifecycle.identity) or {}
            key = lifecycle.identity.output or "uuid"
            return str(outputs.get(key, ""))
        def run_plan(target, phase, rounds):
            plan = next(p for p in plans if p.get("id") == target.plan_id)
            state=self.scheduler.states[target.id]
            def progress(_round,snapshot):
                state.tasks=[vars(item) for item in snapshot.tasks];state.variables=[vars(item) for item in snapshot.variables];state.current_task=snapshot.current_task
            return _run_account_plan(self.context,library,popup_definitions,plan,max(1,rounds),progress,plan_states[target.id],self.completion_store,target.id)
        if lifecycle.schema_version == 2:
            def run_account(target, phase, rounds, state):
                state.identity_status = "checking"
                def before_node(node, kind, step):
                    state.phase, state.current_node_id, state.current_route = kind, node, None
                    state.lifecycle_trace.append({"node_id":node,"kind":kind,"step":step,"status":"running"})
                    state.lifecycle_trace[:]=state.lifecycle_trace[-100:]
                def after_node(node, kind, step, route):
                    state.current_route=route
                    state.lifecycle_trace.append({"node_id":node,"kind":kind,"step":step,"status":"completed","route":route})
                    state.lifecycle_trace[:]=state.lifecycle_trace[-100:]
                if phase == "completion" and target.id in completion_plan_started:
                    result = run_plan(target, phase, rounds)
                else:
                    result = run_lifecycle_graph(lifecycle.graph, credentials[target.id],
                        lambda binding, _credentials: execute(target, binding),
                        lambda: run_plan(target, phase, rounds),
                        continue_after_plan_failure=account_failure_policy=="continue-after-safe-exit",
                        hold_after_incomplete_plan=phase == "completion",
                        on_node=before_node,on_node_after=after_node,
                        stop_requested=lambda:self.scheduler.status=="stopped")
                if phase == "completion":
                    if result is not None and not result.completion_done:
                        completion_plan_started.add(target.id)
                    else:
                        completion_plan_started.discard(target.id)
                state.identity_status = "passed"
                return result or PlanResult(True, True, [])
            self.scheduler = GraphAccountScheduler(targets, run_account, account_failure_policy)
        else:
            self.scheduler = AccountScheduler(targets, inspect=inspect,
                bootstrap=lambda t: execute(t, lifecycle.bootstrap) is not None if lifecycle.bootstrap else True,
                login=lambda t: execute(t, lifecycle.login) is not None,
                select_server=lambda t: execute(t, lifecycle.server) is not None if lifecycle.server else False,
                identify=identify, run_plan=run_plan, logout=lambda t: execute(t, lifecycle.logout) is not None,
                account_failure_policy=account_failure_policy)
        self.lease.acquire("account-daemon"); self.scheduler.start(); self.status, self.error = "running", ""
        def work():
            try:
                while self.scheduler.step(): pass
                self.status, self.error = self.scheduler.status, self.scheduler.error
            except Exception as exc: self.status, self.error = "failed", str(exc)
            finally: self.lease.release("account-daemon")
        self.thread = threading.Thread(target=work, name="account-daemon", daemon=True); self.thread.start()

    def stop(self):
        if self.scheduler: self.scheduler.stop("用户停止")
        if self.context: self.context.preemption.request("account-daemon-stop", 1_000_000)
        if self.thread: self.thread.join(timeout=3)
        if self.context:
            frame_source = getattr(self.context, "frame_source", None)
            if frame_source is not None and hasattr(frame_source, "close"):
                try:
                    frame_source.close()
                except Exception:  # noqa: BLE001
                    pass
            self.context.frame_source = None
        self.status = "stopped"

    def snapshot(self):
        value = self.scheduler.snapshot() if self.scheduler else {"phase": "idle", "current_account": None, "accounts": []}
        accounts={account.id:account for account in self.account_store.list()}
        for item in value.get("accounts", []):
            item.setdefault("current_node_id", item.get("current_task"))
            account=accounts.get(item.get("account_id"))
            if account:
                item["account_name"]=account.name
                item["account_fields"]={key:field for key,field in account.fields.items() if not self.account_store.field_definitions.get(key,{}).get("secret")}
        secret_keys={key for key,spec in self.account_store.field_definitions.items() if spec.get("secret")}
        if "account_uuid" in secret_keys or "uuid" in secret_keys:
            for item in value.get("accounts",[]): item["account_uuid"]="[REDACTED]"
        if "server" in secret_keys:
            for item in value.get("accounts",[]): item["account_server"]="[REDACTED]"
        return {**value, "status": self.status, "error": self.error, "account_failure_policy":getattr(self,"account_failure_policy","stop-all")}
