from pathlib import Path
import yaml
import numpy as np
import pytest
from shengshu_bot.workflow import TaskDefinitionLoader, WorkflowExecutor
from shengshu_bot.runtime import TaskContext, RunMode, TaskStatus
from shengshu_bot.device import FakeDevice
from shengshu_bot.vision import VisionEngine

def write_task(root, name, steps, **extra):
    folder=root/name; folder.mkdir(parents=True,exist_ok=True)
    raw=dict(schema_version=2,id=name,name=name,screen={'width':720,'height':1280},variables={},templates={},workflows={'main':{'steps':steps}})
    raw.update(extra);(folder/'task.yaml').write_text(yaml.safe_dump(raw),encoding='utf-8')
    return TaskDefinitionLoader().load(folder)

def context(tmp_path):
    return TaskContext(FakeDevice([np.zeros((1280,720,3),np.uint8)]),VisionEngine(),RunMode.DRY_RUN,720,1280,.01,[],tmp_path)

def test_cross_task_inputs_returns_and_local_isolation(tmp_path):
    write_task(tmp_path,'shared',[],variables={'level':{'type':'integer','default':0}},workflows={'main':{'steps':[]},'compute':{'interface':{'inputs':{'level':{'type':'integer'}},'locals':{'sum':{'type':'integer','default':0}},'outputs':{'answer':{'type':'integer'}}},'steps':[{'id':'sum','type':'set','variable':'sum','value':'level + 1'},{'id':'return','type':'return','value':{'outputs':{'answer':'sum'}}}]}})
    for number in (1,2,3):
        task=write_task(tmp_path,f'caller-{number}',[{'id':'call','type':'call-workflow','task':'shared','workflow':'compute','inputs':{'level':'level'},'outputs':{'answer':'result'}},{'id':'check','type':'assert','condition':f'result == {number+1} and level == {number}'}],variables={'level':{'type':'integer','default':number},'result':{'type':'integer','default':0}})
        ctx=context(tmp_path);result=WorkflowExecutor().run(task,ctx)
        assert result.status==TaskStatus.SUCCESS,result.message
        assert 'sum' not in ctx.variables.snapshot()

def test_cross_task_missing_input_and_cycle_rejected_before_actions(tmp_path):
    from shengshu_bot.workflow.library import WorkflowLibrary
    write_task(tmp_path,'shared',[],workflows={'main':{'interface':{'inputs':{'level':{'type':'integer'}}},'steps':[]}})
    caller=write_task(tmp_path,'caller',[{'id':'call','type':'call-workflow','task':'shared','workflow':'main'}])
    with pytest.raises(ValueError,match='level'):WorkflowLibrary(tmp_path).validate(caller)
    write_task(tmp_path,'shared',[{'id':'back','type':'call-workflow','task':'caller','workflow':'main'}],workflows={'main':{'interface':{},'steps':[{'id':'back','type':'call-workflow','task':'caller','workflow':'main'}]}})
    with pytest.raises(ValueError):WorkflowLibrary(tmp_path).validate(caller)

def test_call_workflow_crosses_task_popup_and_scene_documents(tmp_path):
    from shengshu_bot.workflow.library import WorkflowLibrary
    tasks=tmp_path/'tasks';write_task(tasks,'leaf',[])
    scene=tmp_path/'scenes'/'home';scene.mkdir(parents=True)
    popup=tmp_path/'interrupts'/'notice';popup.mkdir(parents=True)
    def document(path,id,steps):
        path.write_text(yaml.safe_dump({'schema_version':2,'id':id,'name':id,'screen':{'width':720,'height':1280},'variables':{},'templates':{},'workflows':{'main':{'steps':[]},'part':{'interface':{},'steps':steps}}}),encoding='utf-8')
    document(scene/'workflows.yaml','scene-home-routes',[{'id':'task','type':'call-workflow','task':'leaf','workflow':'main'}])
    document(popup/'workflows.yaml','notice-popup',[{'id':'scene','type':'call-workflow','document_kind':'scene','task':'scene.home','workflow':'part'}])
    caller=write_task(tasks,'caller',[{'id':'popup','type':'call-workflow','document_kind':'popup','task':'notice','workflow':'part'}])
    library=WorkflowLibrary(tasks);library.validate(caller)
    ctx=context(tmp_path);ctx.workflow_library=library
    assert WorkflowExecutor().run(caller,ctx).status==TaskStatus.SUCCESS

def test_user_parameters_do_not_modify_defaults(tmp_path):
    task=write_task(tmp_path,'param',[{'id':'check','type':'assert','condition':'level == 2'}],variables={'level':{'type':'integer','default':0}},user_parameters={'level':{'variable':'level','label':'药水等级','choices':[1,2,3],'default':1}})
    ctx=context(tmp_path);result=WorkflowExecutor().run(task,ctx,inputs={'level':2})
    assert result.status==TaskStatus.SUCCESS,result.message
    assert task.variables['level'].default==0
    with pytest.raises(ValueError):WorkflowExecutor().run(task,ctx,inputs={'level':9})

def test_reference_protection_type_check_and_fixed_dependency_version(tmp_path):
    from shengshu_bot.workbench.documents import TaskDocumentService
    from shengshu_bot.workflow.library import WorkflowLibrary
    signature={'inputs':{'level':{'type':'integer'}},'outputs':{}}
    target=write_task(tmp_path,'shared',[],workflows={'main':{'steps':[]},'part':{'interface':signature,'steps':[{'id':'check','type':'assert','condition':'level == 1'}]}})
    caller=write_task(tmp_path,'caller',[{'id':'call','type':'call-workflow','task':'shared','workflow':'part','inputs':{'level':1}}])
    library=WorkflowLibrary(tmp_path);library.validate(caller)
    service=TaskDocumentService(tmp_path);doc=service.load('shared')
    del doc.raw['workflows']['part']
    with pytest.raises(ValueError,match='引用'):service.preview('shared',doc.revision,yaml.safe_dump(doc.raw))
    bad=write_task(tmp_path,'bad',[{'id':'call','type':'call-workflow','task':'shared','workflow':'part','inputs':{'level':'"wrong"'}}])
    with pytest.raises(ValueError,match='类型'):library.validate(bad)
    write_task(tmp_path,'shared',[],workflows={'main':{'steps':[]},'part':{'interface':signature,'steps':[{'id':'fail','type':'fail'}]}})
    ctx=context(tmp_path);ctx.workflow_library=library
    assert WorkflowExecutor().run(caller,ctx).status==TaskStatus.SUCCESS

def test_unsigned_local_return_is_isolated_and_cross_scope_access_rejected(tmp_path):
    with pytest.raises(ValueError,match='value'):
        write_task(tmp_path,'legacy',[],variables={'value':{'type':'integer','default':0}},workflows={'main':{'steps':[]},'part':{'steps':[{'id':'set','type':'set','variable':'value','value':2}]}})
    task=write_task(tmp_path,'isolated',[{'id':'call','type':'call-workflow','workflow':'part'},{'id':'after','type':'set','variable':'value','value':3}],variables={'value':{'type':'integer','default':0}},workflows={'main':{'steps':[{'id':'call','type':'call-workflow','workflow':'part'},{'id':'after','type':'set','variable':'value','value':3}]},'part':{'steps':[{'id':'finish','type':'return'}]}})
    ctx=context(tmp_path)
    assert WorkflowExecutor().run(task,ctx).status==TaskStatus.SUCCESS
    assert ctx.variables.get('value')==3


def test_same_template_name_resolves_in_callee_directory(tmp_path):
    import cv2
    from shengshu_bot.workbench.debug import DebugController,RuntimeEventSink
    image=np.random.default_rng(8).integers(0,255,(1280,720,3),np.uint8)
    for name,crop in [('shared',image[0:30,0:30]),('caller',255-image[0:30,0:30])]:
        folder=tmp_path/name;folder.mkdir();cv2.imwrite(str(folder/'entry.png'),crop)
    templates={'entry':{'file':'entry.png','threshold':.999,'region':{'x':0,'y':0,'width':80,'height':80}}}
    write_task(tmp_path,'shared',[],templates=templates,workflows={'main':{'steps':[]},'part':{'interface':{},'steps':[{'id':'same-node','type':'assert','condition':'matches("entry")'}]}})
    caller=write_task(tmp_path,'caller',[{'id':'same-node','type':'call-workflow','task':'shared','workflow':'part'}],templates=templates)
    ctx=context(tmp_path);ctx.device=FakeDevice([image]);sink=RuntimeEventSink();ctx.event_sink=sink;ctx.debug_controller=DebugController(sink)
    result=WorkflowExecutor().run(caller,ctx)
    assert result.status==TaskStatus.SUCCESS,result.message
    assert {entry['task_id'] for entry in sink.snapshot()['qualified_nodes'].values()}=={'caller','shared'}

def test_variable_frame_tracks_ocr_regex_and_set_outputs(tmp_path):
    from shengshu_bot.ocr import FixedOcrService,OcrResult
    from shengshu_bot.workbench.debug import DebugController,RuntimeEventSink
    variables={'raw':{'type':'string','default':''},'confidence':{'type':'float','default':0},'accepted':{'type':'boolean','default':False},'matched':{'type':'boolean','default':False},'remain':{'type':'string','default':''},'count':{'type':'integer','default':0}}
    steps=[{'id':'read','type':'ocr','output':'raw','confidence_output':'confidence','accepted_output':'accepted'},{'id':'extract','type':'regex','input':'raw','pattern':r'(?P<remain>\d+)','matched_output':'matched','groups':{'remain':{'output':'remain'}}},{'id':'convert','type':'set','variable':'count','value':'int(remain)'}]
    task=write_task(tmp_path,'variables',steps,variables=variables)
    ctx=context(tmp_path);ctx.ocr_service=FixedOcrService(OcrResult('剩余 2',.95));sink=RuntimeEventSink();ctx.event_sink=sink;ctx.debug_controller=DebugController(sink)
    assert WorkflowExecutor().run(task,ctx).status==TaskStatus.SUCCESS
    frame=sink.snapshot()['variable_frames'][0]
    assert frame['variables']=={'raw':'剩余 2','confidence':.95,'accepted':True,'matched':True,'remain':'2','count':2}
    assert not frame['active'] and frame['node_id']=='convert'

def test_required_parameter_without_default_is_editable_but_requires_run_input(tmp_path):
    task=write_task(tmp_path,'required',[],variables={'level':{'type':'integer','default':0}},user_parameters={'level':{'required':True,'choices':[1,2]}})
    with pytest.raises(ValueError,match='必填'):WorkflowExecutor().run(task,context(tmp_path))
    assert WorkflowExecutor().run(task,context(tmp_path),inputs={'level':1}).status==TaskStatus.SUCCESS


def test_empty_main_interface_preserves_public_override_and_root_status(tmp_path):
    task=write_task(tmp_path,'signed',[],variables={'level':{'type':'integer','default':0}},user_parameters={'level':{'default':1}},workflows={'main':{'interface':{},'steps':[{'id':'check','type':'assert','condition':'level == 2'},{'id':'done','type':'return','value':{'status':'completed'}}]}})
    ctx=context(tmp_path)
    assert WorkflowExecutor().run(task,ctx,inputs={'level':2}).status==TaskStatus.COMPLETED
    assert ctx.variables.get('level')==2
