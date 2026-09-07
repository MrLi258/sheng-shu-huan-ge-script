from pathlib import Path

import cv2
import numpy as np
import pytest

from shengshu_bot.device import FakeDevice, DeviceError
from shengshu_bot.ocr import OcrResult
from shengshu_bot.runtime import RunMode, TaskContext, TaskStatus
from shengshu_bot.vision import VisionEngine
from shengshu_bot.workflow import TaskDefinitionLoader, WorkflowExecutor
from shengshu_bot.workflow.loader import TaskValidationError
from shengshu_bot.workflow.expressions import ExpressionError, ExpressionEvaluator
from shengshu_bot.workflow.values import ValueType, VariableDefinition, VariableStore


def _screen(template: np.ndarray, *points: tuple[int, int]) -> np.ndarray:
    screen=np.zeros((1280,720,3),np.uint8)
    for x,y in points:screen[y:y+template.shape[0],x:x+template.shape[1]]=template
    return screen

def _task(tmp_path: Path, steps: list[dict], variables: dict | None = None, points=((60,100),(60,220))):
    root=tmp_path/'candidates';root.mkdir(parents=True)
    rng=np.random.default_rng(23);template=rng.integers(1,255,(13,17,3),dtype=np.uint8)
    cv2.imwrite(str(root/'boss.png'),template)
    raw={'schema_version':2,'id':'candidates','name':'候选','screen':{'width':720,'height':1280},
         'variables':variables or {'candidates':{'type':'match-list'},'current':{'type':'match'},'index':{'type':'integer','default':0}},
         'templates':{'boss':{'file':'boss.png','threshold':.999,'region':{'x':0,'y':0,'width':720,'height':1280}}},
         'workflows':{'main':{'steps':steps}}}
    return root,raw,template,_screen(template,*points)

def _context(root: Path, screens: list[np.ndarray]):
    return TaskContext(FakeDevice(screens,advance_on_action=True),VisionEngine(),RunMode.EXECUTE,720,1280,.01,[],root/'failures')

def _find_and_loop(body: list[dict], *, on_missing='fail'):
    return [
        {'id':'find','type':'match','target':{'template':'boss','selection':{'order':'top-to-bottom'}},'output':'candidates'},
        {'id':'each','type':'for-each-match','items':'candidates','item':'current','index':'index','on_missing':on_missing,'relocalize_radius_pixels':24,'max_iterations':10,'max_duration_seconds':5,'body':body},
    ]

def test_match_list_expression_and_loader_rejects_unsafe_subscript(tmp_path):
    values=VariableStore({'candidates':VariableDefinition('candidates',ValueType.MATCH_LIST,()),'index':VariableDefinition('index',ValueType.INTEGER,0)})
    assert ExpressionEvaluator(values).evaluate('len(candidates)')==0
    with pytest.raises(ExpressionError,match='越界'):ExpressionEvaluator(values).evaluate('candidates[-1]')
    with pytest.raises(ExpressionError,match='下标访问'):ExpressionEvaluator.validate('text[0]',{'text':VariableDefinition('text',ValueType.STRING,'')})
    root,raw,_,_= _task(tmp_path,[])
    raw['workflows']['main']['steps']=[{'id':'bad','type':'set','variable':'index','value':'candidates[1:2]'}]
    with pytest.raises(ValueError,match='列表索引'):TaskDefinitionLoader().load_raw(raw,root)

def test_for_each_match_clicks_frozen_candidates_and_relocalizes(tmp_path):
    root,raw,template,screen=_task(tmp_path,_find_and_loop([{'id':'tap','type':'click','target':{'variable':'current'}}]))
    task=TaskDefinitionLoader().load_raw(raw,root);ctx=_context(root,[screen,screen])
    result=WorkflowExecutor().run(task,ctx)
    assert result.status==TaskStatus.SUCCESS
    assert ctx.device.actions==[('tap',68,106),('tap',68,226)]

def test_for_each_empty_list_succeeds_and_break_continue_are_nearest_loop(tmp_path):
    root,raw,template,screen=_task(tmp_path,_find_and_loop([{'id':'skip-first','type':'if','condition':'index == 0','then':[{'id':'next','type':'continue'}],'else':[{'id':'stop','type':'break'}]}]))
    task=TaskDefinitionLoader().load_raw(raw,root)
    assert WorkflowExecutor().run(task,_context(root,[screen])).status==TaskStatus.SUCCESS
    root2,raw2,template2,screen2=_task(tmp_path/'empty',_find_and_loop([{'id':'bad','type':'fail','message':'不应执行'}]),points=())
    assert WorkflowExecutor().run(TaskDefinitionLoader().load_raw(raw2,root2),_context(root2,[screen2])).status==TaskStatus.SUCCESS

def test_match_candidate_is_accepted_by_ocr_click_and_inner_match(tmp_path):
    class Ocr:
        def __init__(self):self.regions=[]
        def recognize(self,_screen,region,_preprocess):self.regions.append(region);return OcrResult('ok',1)
    root,raw,template,screen=_task(tmp_path,[])
    inner=template[:5,:6].copy();cv2.imwrite(str(root/'inner.png'),inner)
    raw['templates']['inner']={'file':'inner.png','threshold':.999}
    raw['variables'].update({'text':{'type':'string','default':''},'confidence':{'type':'float','default':0.0},'accepted':{'type':'boolean','default':False},'inner':{'type':'match'}})
    raw['workflows']['main']['steps']=_find_and_loop([
        {'id':'read','type':'ocr','region':{'match':'current'},'output':'text','confidence_output':'confidence','accepted_output':'accepted'},
        {'id':'inner-find','type':'match','target':{'template':'inner','within':{'match':'current'}},'output':'inner'},
    ])
    ocr=Ocr();ctx=_context(root,[screen]);ctx.ocr_service=ocr
    assert WorkflowExecutor().run(TaskDefinitionLoader().load_raw(raw,root),ctx).status==TaskStatus.SUCCESS
    assert [(r.x,r.y,r.width,r.height) for r in ocr.regions]==[(60,100,17,13),(60,220,17,13)]

def test_for_each_missing_candidate_fails_or_skips(tmp_path):
    root,raw,template,first=_task(tmp_path,_find_and_loop([{'id':'tap','type':'click','target':{'variable':'current'}}]))
    missing=np.zeros_like(first)
    assert WorkflowExecutor().run(TaskDefinitionLoader().load_raw(raw,root),_context(root,[first,missing])).status==TaskStatus.FAILED
    raw['workflows']['main']['steps']=_find_and_loop([{'id':'tap','type':'click','target':{'variable':'current'}}],on_missing='skip')
    result=WorkflowExecutor().run(TaskDefinitionLoader().load_raw(raw,root),_context(root,[first,missing]))
    assert result.status==TaskStatus.SUCCESS

@pytest.mark.parametrize("strategy,expected", [("none", TaskStatus.SUCCESS), ("recheck", TaskStatus.FAILED)])
def test_candidate_validation_controls_post_action_click(tmp_path, strategy, expected):
    root,raw,template,first=_task(tmp_path,_find_and_loop([], on_missing="fail"),points=((60,100),))
    raw['variables']['pointish']={'type':'match'}
    raw['workflows']['main']['steps']=[
        {'id':'find','type':'match','target':{'template':'boss'},'output':'pointish'},
        {'id':'move','type':'swipe','start':{'x':10,'y':10},'end':{'x':10,'y':20}},
        {'id':'tap','type':'click','target':{'variable':'pointish'},'candidate_validation':strategy},
    ]
    blank=np.zeros_like(first)
    context=_context(root,[first,blank])
    result=WorkflowExecutor().run(TaskDefinitionLoader().load_raw(raw,root),context)
    assert result.status==expected
    if strategy=="none": assert context.device.actions[-1] == ('tap',68,106)

def test_on_error_skip_node_and_skip_task_emit_origin_once(tmp_path):
    root,raw,_,screen=_task(tmp_path,[])
    raw['variables']['value']={'type':'integer','default':0}
    raw['workflows']['main']['steps']=[
        {'id':'bad','type':'fail','message':'业务失败','on_error':'skip-node'},
        {'id':'after','type':'set','variable':'value','value':1},
    ]
    events=[]
    class Sink:
        def publish(self,kind,**data): events.append((kind,data))
    context=_context(root,[screen]);context.event_sink=Sink()
    task=TaskDefinitionLoader().load_raw(raw,root)
    assert WorkflowExecutor().run(task,context).status==TaskStatus.SUCCESS
    assert context.variables.get('value')==1
    assert [kind for kind,_ in events].count('node-failed')==1
    handled=[data for kind,data in events if kind=='node-error-handled'][0]
    assert handled['origin_node_id']=='bad' and handled['boundary_node_id']=='bad'
    raw['workflows']['main']['steps'][0]['on_error']='skip-task'
    context=_context(root,[screen]);context.event_sink=Sink()
    assert WorkflowExecutor().run(TaskDefinitionLoader().load_raw(raw,root),context).status==TaskStatus.SKIPPED

def test_device_error_cannot_be_swallowed_by_on_error(tmp_path):
    root,raw,_,screen=_task(tmp_path,[])
    raw['workflows']['main']['steps']=[{'id':'tap','type':'click','target':{'template':'boss'},'on_error':'skip-node'}]
    context=_context(root,[screen]);context.device.online=False
    assert WorkflowExecutor().run(TaskDefinitionLoader().load_raw(raw,root),context).status==TaskStatus.FAILED

def test_candidate_relocalize_uses_custom_radius(tmp_path):
    root,raw,template,first=_task(tmp_path,[] ,points=((60,100),))
    raw['variables']['candidate']={'type':'match'}
    raw['workflows']['main']['steps']=[
        {'id':'find','type':'match','target':{'template':'boss'},'output':'candidate'},
        {'id':'move','type':'swipe','start':{'x':10,'y':10},'end':{'x':10,'y':20}},
        {'id':'tap','type':'click','target':{'variable':'candidate'},'candidate_validation':'relocalize','candidate_relocalize_radius_pixels':15},
    ]
    shifted=_screen(template,(70,105))
    context=_context(root,[first,shifted]);assert WorkflowExecutor().run(TaskDefinitionLoader().load_raw(raw,root),context).status==TaskStatus.SUCCESS
    assert context.device.actions[-1]==('tap',78,111)
    raw['workflows']['main']['steps'][-1]['candidate_relocalize_radius_pixels']=5
    context=_context(root,[first,shifted]);assert WorkflowExecutor().run(TaskDefinitionLoader().load_raw(raw,root),context).status==TaskStatus.FAILED


def test_for_each_relocalizes_from_each_candidates_latest_center(tmp_path):
    points=((60,100),(60,220),(60,340))
    root,raw,template,first=_task(tmp_path,_find_and_loop([{'id':'tap','type':'click','target':{'variable':'current'}}]),points=points)
    raw['workflows']['main']['steps'][1]['relocalize_radius_pixels']=15
    shifted_once=_screen(template,*((x+10,y) for x,y in points))
    shifted_twice=_screen(template,*((x+20,y) for x,y in points))
    context=_context(root,[first,shifted_once,shifted_twice])
    result=WorkflowExecutor().run(TaskDefinitionLoader().load_raw(raw,root),context)
    assert result.status==TaskStatus.SUCCESS
    assert context.device.actions==[('tap',68,106),('tap',78,226),('tap',88,346)]

def test_candidate_missing_outside_loop_can_skip_but_loop_on_missing_wins(tmp_path):
    root,raw,template,first=_task(tmp_path,[],points=((60,100),))
    raw['variables']['candidate']={'type':'match'}
    raw['workflows']['main']['steps']=[
        {'id':'find','type':'match','target':{'template':'boss'},'output':'candidate'},
        {'id':'move','type':'swipe','start':{'x':10,'y':10},'end':{'x':10,'y':20}},
        {'id':'tap','type':'click','target':{'variable':'candidate'},'candidate_validation':'recheck','on_error':'skip-node'},
    ]
    blank=np.zeros_like(first);context=_context(root,[first,blank])
    assert WorkflowExecutor().run(TaskDefinitionLoader().load_raw(raw,root),context).status==TaskStatus.SUCCESS
    root,raw,template,first=_task(tmp_path/'loop',[],points=((60,100),))
    raw['variables']['candidate']={'type':'match'}
    raw['workflows']['main']['steps']=[
        {'id':'find','type':'match','target':{'template':'boss'},'output':'candidates'},
        {'id':'each','type':'for-each-match','items':'candidates','item':'current','index':'index','on_missing':'skip','max_iterations':2,'max_duration_seconds':2,
         'body':[{'id':'move','type':'swipe','start':{'x':10,'y':10},'end':{'x':10,'y':20}}, {'id':'tap','type':'click','target':{'variable':'current'},'candidate_validation':'recheck','on_error':'skip-node'}]},
    ]
    assert WorkflowExecutor().run(TaskDefinitionLoader().load_raw(raw,root),_context(root,[first,blank])).status==TaskStatus.SUCCESS

@pytest.mark.parametrize('kind', ['if','while','for-each-match'])
def test_structured_node_can_handle_child_business_failure(tmp_path, kind):
    root,raw,template,screen=_task(tmp_path,[] ,points=((60,100),))
    raw['variables']['value']={'type':'integer','default':0}
    child={'id':'bad','type':'fail','message':'expected'}
    if kind=='if': node={'id':'container','type':'if','condition':'true','on_error':'skip-node','then':[child],'else':[]}
    elif kind=='while': node={'id':'container','type':'while','condition':'true','max_iterations':1,'max_duration_seconds':1,'on_error':'skip-node','body':[child]}
    else:
        node={'id':'find','type':'match','target':{'template':'boss'},'output':'candidates'}
        node2={'id':'container','type':'for-each-match','items':'candidates','item':'current','index':'index','max_iterations':2,'max_duration_seconds':1,'on_error':'skip-node','body':[child]}
    raw['workflows']['main']['steps']=([node,node2] if kind=='for-each-match' else [node])+[{'id':'after','type':'set','variable':'value','value':1}]
    result=WorkflowExecutor().run(TaskDefinitionLoader().load_raw(raw,root),_context(root,[screen]))
    assert result.status==TaskStatus.SUCCESS

def test_input_validation_error_can_skip_node(tmp_path):
    root,raw,_,screen=_task(tmp_path,[])
    raw['variables']['long_text']={'type':'string','default':'x'*1025}
    raw['workflows']['main']['steps']=[{'id':'input','type':'input-text','value':'long_text','on_error':'skip-node'}]
    assert WorkflowExecutor().run(TaskDefinitionLoader().load_raw(raw,root),_context(root,[screen])).status==TaskStatus.SUCCESS

@pytest.mark.parametrize('field,value', [
    ('on_error','retry'), ('candidate_validation','refresh'),
    ('candidate_relocalize_radius_pixels',-1), ('candidate_relocalize_radius_pixels',201),
])
def test_candidate_and_error_policy_schema_validation(tmp_path, field, value):
    root,raw,_,screen=_task(tmp_path,[])
    raw['variables']['candidate']={'type':'match'}
    raw['workflows']['main']['steps']=[{'id':'tap','type':'click','target':{'variable':'candidate'},field:value}]
    with pytest.raises(TaskValidationError):TaskDefinitionLoader().load_raw(raw,root)

def test_old_candidate_consumer_yaml_uses_compatible_defaults(tmp_path):
    root,raw,_,screen=_task(tmp_path,[])
    raw['variables']['candidate']={'type':'match'}
    raw['workflows']['main']['steps']=[{'id':'tap','type':'click','target':{'variable':'candidate'}}]
    task=TaskDefinitionLoader().load_raw(raw,root)
    descriptor=next(item for item in __import__('shengshu_bot.workflow.descriptors',fromlist=['NodeTypeRegistry']).NodeTypeRegistry().list() if item.type=='click')
    assert next(field for field in descriptor.fields if field.name=='candidate_validation').default=='recheck'
    assert next(field for field in descriptor.fields if field.name=='candidate_relocalize_radius_pixels').default==24
    assert next(field for field in descriptor.fields if field.name=='on_error').default=='fail'
