from pathlib import Path

import numpy as np
import pytest
import yaml

from shengshu_bot.device import FakeDevice
from shengshu_bot.ocr import FixedOcrService,OcrResult
from shengshu_bot.runtime import RunMode,TaskContext,TaskStatus
from shengshu_bot.vision import VisionEngine
from shengshu_bot.workflow import TaskDefinitionLoader,TaskValidationError,WorkflowExecutor


def task(tmp_path,value='account',**node):
    root=tmp_path/'login';root.mkdir()
    raw={'schema_version':2,'id':'login','name':'登录','screen':{'width':720,'height':1280},
         'variables':{'account':{'type':'string','default':'demo@example.com'},'seen':{'type':'string','default':''},'confidence':{'type':'float','default':0.0},'accepted':{'type':'boolean','default':False}},'templates':{},
         'workflows':{'main':{'steps':[{'id':'account','type':'input-text','value':value,**node},{'id':'observe','type':'ocr','output':'seen','confidence_output':'confidence','accepted_output':'accepted'},{'id':'done','type':'return'}]}}}
    (root/'task.yaml').write_text(yaml.safe_dump(raw,sort_keys=False),encoding='utf-8')
    return root


def context(tmp_path,mode=RunMode.EXECUTE):
    return TaskContext(FakeDevice([np.zeros((1280,720,3),np.uint8)]),VisionEngine(),mode,720,1280,.01,[],tmp_path/'failures',ocr_service=FixedOcrService(OcrResult('login',1)))


def test_input_text_executes_expression(tmp_path):
    loaded=TaskDefinitionLoader().load(task(tmp_path,clear_existing=False,submit='tab'))
    ctx=context(tmp_path);result=WorkflowExecutor().run(loaded,ctx)
    assert result.status==TaskStatus.SUCCESS
    assert ctx.device.actions==[("input-text","demo@example.com",False,"tab")]


def test_consecutive_device_actions_and_direct_return_are_allowed(tmp_path):
    root=task(tmp_path)
    raw=yaml.safe_load((root/'task.yaml').read_text(encoding='utf-8'))
    raw['workflows']['main']['steps']=[
        {'id':'account','type':'input-text','value':'account','submit':'tab'},
        {'id':'password','type':'input-text','value':'"secret"'},
        {'id':'done','type':'return','value':{'status':'success'}},
    ]
    result=WorkflowExecutor().run(TaskDefinitionLoader().load_raw(raw,root),ctx:=context(tmp_path))
    assert result.status==TaskStatus.SUCCESS
    assert ctx.device.actions==[("input-text","demo@example.com",True,"tab"),("input-text","secret",True,"none")]


def test_input_text_dry_run_validates_without_device_action(tmp_path):
    loaded=TaskDefinitionLoader().load(task(tmp_path,value='"a b%sc"'))
    ctx=context(tmp_path,RunMode.DRY_RUN)
    assert WorkflowExecutor().run(loaded,ctx).status==TaskStatus.SUCCESS
    assert ctx.device.actions==[]


@pytest.mark.parametrize('value,match',[("1","必须返回 string"),("'中文'","仅支持可打印 ASCII")])
def test_input_text_rejects_wrong_type_or_character(tmp_path,value,match):
    root=task(tmp_path,value=value)
    if value=="1":
        with pytest.raises(TaskValidationError,match=match):TaskDefinitionLoader().load(root)
    else:
        result=WorkflowExecutor().run(TaskDefinitionLoader().load(root),context(tmp_path))
        assert result.status==TaskStatus.FAILED and match in result.message
