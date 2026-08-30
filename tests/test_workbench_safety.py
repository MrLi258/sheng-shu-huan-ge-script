import pytest

from shengshu_bot.workbench.documents import TaskDocumentService


def test_save_rolls_back_when_layout_replace_fails(tmp_path, monkeypatch):
    import shengshu_bot.workbench.documents as documents

    service = TaskDocumentService(tmp_path)
    original = service.create("demo", "原任务")
    replace = documents.os.replace

    def fail_layout(source, destination):
        if destination.name == "task.workflow.json":
            raise OSError("模拟磁盘错误")
        return replace(source, destination)

    monkeypatch.setattr(documents.os, "replace", fail_layout)
    with pytest.raises(OSError):
        service.commit("demo", original.revision, original.yaml_text.replace("原任务", "新任务"), {})
    assert service.load("demo").yaml_text == original.yaml_text


def test_origin_rejects_prefix_spoofing_and_other_port():
    from shengshu_bot.workbench.security import local_origin
    assert local_origin("http://127.0.0.1:8000", "127.0.0.1:8000")
    assert not local_origin("http://127.0.0.1:8000@evil.test", "127.0.0.1:8000")
    assert not local_origin("http://127.0.0.1:9000", "127.0.0.1:8000")


def test_device_lease_is_retained_until_owner_releases():
    from shengshu_bot.workbench.security import DeviceLease
    lease = DeviceLease()
    lease.acquire("daemon")
    with pytest.raises(RuntimeError):
        lease.acquire("run")
    lease.release("run")
    assert lease.owner == "daemon"
    lease.release("daemon")
    lease.acquire("run")


def test_debug_hook_pauses_real_executor_and_single_steps(tmp_path):
    import threading
    import numpy as np
    from shengshu_bot.device import FakeDevice
    from shengshu_bot.runtime import RunMode, TaskContext
    from shengshu_bot.vision import VisionEngine
    from shengshu_bot.workbench.debug import DebugController, RuntimeEventSink
    from shengshu_bot.workflow import TaskDefinitionLoader, WorkflowExecutor

    service=TaskDocumentService(tmp_path)
    doc=service.create("demo", "演示")
    text=doc.yaml_text.replace("steps: []", "steps:\n    - {id: first, type: noop}\n    - {id: second, type: noop}")
    service.commit("demo",doc.revision,text,{})
    task=TaskDefinitionLoader().load(tmp_path/"demo")
    sink=RuntimeEventSink();events=sink.subscribe();controller=DebugController(sink)
    controller.set_breakpoints({"first"})
    context=TaskContext(FakeDevice([np.zeros((1280,720,3),np.uint8)]),VisionEngine(),RunMode.DRY_RUN,720,1280,.01,[],tmp_path)
    context.debug_controller=controller;context.event_sink=sink
    thread=threading.Thread(target=lambda:WorkflowExecutor().run(task,context))
    thread.start()
    try:
        assert events.get(timeout=2).type=="workflow-enter"
        assert events.get(timeout=2).type=="node-before"
        assert events.get(timeout=2).type=="paused"
        controller.step_once()
        assert events.get(timeout=2).type=="node-after"
        assert events.get(timeout=2).payload["node_id"]=="second"
        assert events.get(timeout=2).type=="paused"
        controller.continue_run()
    finally:
        controller.stop();thread.join(timeout=2)
    assert not thread.is_alive()
