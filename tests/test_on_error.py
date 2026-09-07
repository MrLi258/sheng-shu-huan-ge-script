from pathlib import Path
from datetime import datetime, timedelta, timezone
import yaml
import numpy as np
from shengshu_bot.workflow import TaskDefinitionLoader, WorkflowExecutor
from shengshu_bot.runtime import TaskContext, RunMode, TaskStatus, PreemptionToken
from shengshu_bot.device import FakeDevice
from shengshu_bot.orchestration.task_runner import TaskRunner
from shengshu_bot.vision import VisionEngine

def task(root: Path, name: str, steps, **extra):
    folder=root/name;folder.mkdir(parents=True)
    raw={'schema_version':2,'id':name,'name':name,'screen':{'width':720,'height':1280},'variables':{},'templates':{},'workflows':{'main':{'steps':steps}}};raw.update(extra)
    (folder/'task.yaml').write_text(yaml.safe_dump(raw),encoding='utf-8')
    return TaskDefinitionLoader().load(folder)

def context(tmp_path):
    return TaskContext(FakeDevice([np.zeros((1280,720,3),np.uint8)]),VisionEngine(),RunMode.DRY_RUN,720,1280,.01,[],tmp_path)

def test_skip_node_continues_and_skip_task_returns_skipped(tmp_path):
    skipped=task(tmp_path,'skip-node',[{'id':'bad','type':'assert','condition':'false','on_error':'skip-node'},{'id':'after','type':'noop'}])
    assert WorkflowExecutor().run(skipped,context(tmp_path)).status==TaskStatus.SUCCESS
    skipped_task=task(tmp_path,'skip-task',[{'id':'bad','type':'assert','condition':'false','on_error':'skip-task'}])
    assert WorkflowExecutor().run(skipped_task,context(tmp_path)).status==TaskStatus.SKIPPED

def test_call_workflow_is_error_boundary(tmp_path):
    child=task(tmp_path,'child',[{'id':'bad','type':'assert','condition':'false'}])
    caller=task(tmp_path,'caller',[{'id':'call','type':'call-workflow','task':'child','workflow':'main','on_error':'skip-node'},{'id':'after','type':'noop'}])
    ctx=context(tmp_path);ctx.workflow_library=None
    assert WorkflowExecutor().run(caller,ctx).status==TaskStatus.SUCCESS

def test_preemption_cannot_be_skipped(tmp_path):
    loaded=task(tmp_path,'preempt',[{'id':'wait','type':'sleep','seconds':0,'on_error':'skip-node'}])
    ctx=context(tmp_path);ctx.preemption.request('test',1)
    assert WorkflowExecutor().run(loaded,ctx).status==TaskStatus.PREEMPTED


def test_stop_deadline_and_automation_block_cannot_be_skipped(tmp_path):
    loaded=task(tmp_path,'safe-boundaries',[{'id':'bad','type':'fail','message':'expected','on_error':'skip-node'}])
    blocked=context(tmp_path);blocked.automation_blocked=True
    assert WorkflowExecutor().run(loaded,blocked).status==TaskStatus.FAILED
    stopped=context(tmp_path);stopped.preemption.request('workbench-stop',1)
    assert WorkflowExecutor().run(loaded,stopped).status==TaskStatus.CANCELLED
    timed=context(tmp_path);timed.execution_deadline=datetime.now(timezone.utc)-timedelta(seconds=1)
    assert WorkflowExecutor().run(loaded,timed).status==TaskStatus.TIMEOUT


def test_task_runner_rejects_skip_task_after_popup_or_scene_block(tmp_path):
    loaded=task(tmp_path,'unsafe-skip',[{'id':'bad','type':'fail','message':'expected','on_error':'skip-task'}])
    ctx=context(tmp_path)
    class Sink:
        def publish(self,kind,**_data):
            if kind=='node-error-handled':ctx.automation_blocked=True
    ctx.event_sink=Sink()
    result=TaskRunner(ctx,recover_before=False,recover_after=False).run(loaded)
    assert result.status==TaskStatus.FAILED and result.home_verified is False
