from dataclasses import replace
from datetime import datetime
import numpy as np
import yaml
from shengshu_bot.device import FakeDevice
from shengshu_bot.vision import VisionEngine,TemplateSpec
from shengshu_bot.geometry import NormalizedRegion
from shengshu_bot.runtime import TaskContext,RunMode,TaskStatus,PreemptionToken
from shengshu_bot.workflow import WorkflowExecutor
from shengshu_bot.workflow.library import WorkflowLibrary
from shengshu_bot.orchestration.interrupts import PopupDefinition
from shengshu_bot.orchestration.popup_handler import NestedPopupHandler,_ProcessingTimer
from shengshu_bot.orchestration.interrupts import load_interrupts,PopupRecognizer

def setup(tmp_path,depth=8):
    library=WorkflowLibrary(tmp_path)
    for name,steps in [('main',['task']),('a',['a1','a2','a3']),('b',['b4','b5','b6']),('c',['c7'])]:
        root=tmp_path/name;root.mkdir()
        (root/'task.yaml').write_text(yaml.safe_dump({'schema_version':2,'id':name,'name':name,'screen':{'width':720,'height':1280},'variables':{},'templates':{},'workflows':{'main':{'steps':[{'id':id,'type':'noop'} for id in steps]}}}),encoding='utf-8')
    definitions={k:PopupDefinition(k,1,k,'main',TemplateSpec(k,tmp_path/'unused.png',k,NormalizedRegion(0,0,1,1),.9),stable_hits=1,max_depth=depth) for k in ('a','b','c')}
    active={'a'}
    class Recognizer:
        def detect(self,screen,definitions,enabled):return [(definitions[k],None) for k in enabled if k in active]
    handler=NestedPopupHandler(definitions,library,Recognizer(),lambda:tuple(definitions),sleep=lambda _:None)
    context=TaskContext(FakeDevice([np.zeros((1280,720,3),np.uint8)]),VisionEngine(),RunMode.EXECUTE,720,1280,.01,[],tmp_path,workflow_library=library,interrupt_checkpoint=handler.checkpoint)
    return library,definitions,active,handler,context

def test_three_level_popups_resume_exact_node_without_replay(tmp_path):
    library,definitions,active,handler,context=setup(tmp_path)
    seen=[]
    class Debug:
        paused=False
        def before_node(self,*_):return False
        def after_node(self,id,*_):
            seen.append(id)
            if id=='a1':active.add('b');handler.observe([(definitions['b'],None)])
            if id=='b4':active.add('c');handler.observe([(definitions['c'],None)])
            if id in {'a3','b6','c7'}:active.discard(id[0])
    context.debug_controller=Debug()
    handler.observe([(definitions['a'],None)])
    result=WorkflowExecutor().run(library.resolve('main'),context)
    assert result.status==TaskStatus.SUCCESS,result.message
    assert seen==['a1','b4','c7','b5','b6','a2','a3','task']
    assert context.device.actions==[]
    assert not handler.stack

def test_preflight_waits_for_stability_and_drains_popup_revealed_after_close(tmp_path):
    library,definitions,active,handler,context=setup(tmp_path)
    handler.definitions['b']=replace(definitions['b'],stable_hits=2)
    seen=[]
    class Debug:
        paused=False
        def before_node(self,*_):return False
        def after_node(self,id,*_):
            seen.append(id)
            if id=='a3':active.remove('a');active.add('b')
            if id=='b6':active.remove('b')
    context.debug_controller=Debug()
    handler.drain(context)
    assert seen==['a1','a2','a3','b4','b5','b6']
    assert not active and not handler.stack

def test_preflight_uses_popup_priority_and_stops_after_one_clean_scan(tmp_path):
    _,definitions,active,handler,context=setup(tmp_path)
    active.add('b');handler.definitions['a']=replace(definitions['a'],priority=1);handler.definitions['b']=replace(definitions['b'],priority=10)
    seen=[]
    class Debug:
        paused=False
        def before_node(self,*_):return False
        def after_node(self,id,*_):
            seen.append(id)
            if id=='b6':active.remove('b')
            if id=='a3':active.remove('a')
    context.debug_controller=Debug();handler.drain(context)
    assert seen==['b4','b5','b6','a1','a2','a3']

def test_same_popup_definition_can_clear_multiple_stacked_instances(tmp_path):
    library,definitions,active,handler,context=setup(tmp_path)
    layers=[2];handler.definitions['a']=replace(definitions['a'],cooldown_seconds=0)
    class Recognizer:
        def detect(self,screen,definitions,enabled):return [(definitions['a'],None)] if 'a' in enabled and layers[0] else []
    handler.recognizer=Recognizer();seen=[]
    class Debug:
        paused=False
        def before_node(self,*_):return False
        def after_node(self,id,*_):
            seen.append(id)
            if id=='a3':layers[0]-=1
    context.debug_controller=Debug();handler.drain(context)
    assert layers==[0]
    assert seen==['a1','a2','a3','a1','a2','a3']
    assert not handler.stack and not context.automation_blocked

def test_stale_candidate_is_discarded_and_depth_failure_stops_chain(tmp_path):
    library,definitions,active,handler,context=setup(tmp_path,depth=1)
    handler.observe([(definitions['a'],None)])
    active.clear()
    assert WorkflowExecutor().run(library.resolve('main'),context).status==TaskStatus.SUCCESS
    active.add('a');handler.episodes.clear();handler.observe([(definitions['a'],None)])
    class Debug:
        paused=False
        def before_node(self,*_):return False
        def after_node(self,id,*_):
            if id=='a1':active.add('b');handler.observe([(definitions['b'],None)])
    context.debug_controller=Debug()
    result=WorkflowExecutor().run(library.resolve('main'),context)
    assert result.status==TaskStatus.FAILED and '深度' in result.message
    assert context.automation_blocked and not handler.stack

def test_timeout_and_stop_unwind_the_stack(tmp_path):
    library,definitions,active,handler,context=setup(tmp_path)
    ticks=[0.0];handler.clock=lambda:ticks[0]
    class Debug:
        paused=False
        def before_node(self,*_):return False
        def after_node(self,id,*_):
            if id=='a1':ticks[0]=61
    context.debug_controller=Debug();handler.observe([(definitions['a'],None)])
    result=WorkflowExecutor().run(library.resolve('main'),context)
    assert result.status==TaskStatus.FAILED and '超时' in result.message
    assert not handler.stack
    context.preemption.request('user-stop',1000000)
    assert WorkflowExecutor().run(library.resolve('main'),context).status==TaskStatus.PREEMPTED
    assert context.device.actions==[]

def test_stability_episode_priority_and_paused_detection(tmp_path):
    library,definitions,active,handler,context=setup(tmp_path)
    handler.definitions['a']=replace(definitions['a'],stable_hits=2)
    definition=handler.definitions['a']
    handler.observe([(definition,None)]);assert not handler.pending
    handler.observe([(definition,None)]);episode=handler.pending['a']
    handler.observe([(definition,None)]);assert handler.pending['a']==episode
    class Debug:paused=True
    context.debug_controller=Debug()
    executor=WorkflowExecutor();executor._context=context
    handler.checkpoint(executor)
    assert handler.pending and not context.device.actions
    handler.observe([]);assert not handler.pending

def test_observe_keeps_candidate_when_static_frame_skipped(tmp_path):
    """静止帧门控跳过（skipped）不得清空待稳定候选；维持命中后才凑齐 stable_hits。"""
    library,definitions,active,handler,context=setup(tmp_path)
    definition=replace(definitions['a'],stable_hits=2);handler.definitions['a']=definition
    handler.observe([(definition,None)])
    assert handler.hits.get('a')==1 and not handler.pending
    assert set(handler.sustain_ids())=={'a'}
    # 静止帧门控整轮跳过：候选保持，不清零、不入队
    handler.observe([],skipped=('a',))
    assert handler.hits.get('a')==1 and not handler.pending
    assert set(handler.sustain_ids())=={'a'}
    # 模板 gate 维持命中：hits=2 稳定入队，此后不再需要 sustain
    handler.observe([(definition,None)])
    assert handler.pending.get('a') is not None
    assert 'a' not in handler.sustain_ids()
    # 真正评估为空（skipped 不含 a）才清空（旧行为不变）
    handler.observe([],skipped=())
    assert not handler.pending and 'a' not in handler.hits

def test_observe_skipped_default_empty_keeps_legacy_clear(tmp_path):
    """不传 skipped（工作线程扫描路径）时，未命中依旧立即清空。"""
    library,definitions,active,handler,context=setup(tmp_path)
    definition=replace(definitions['a'],stable_hits=2);handler.definitions['a']=definition
    handler.observe([(definition,None)])
    handler.observe([])
    assert handler.hits.get('a') is None

def test_stable_popup_can_queue_without_preempting_workflow(tmp_path):
    from shengshu_bot.orchestration.arbiter import InterruptRequest,InterruptSource,RuntimeArbiter
    _,definitions,_,handler,_=setup(tmp_path)
    handler.definitions['a']=replace(definitions['a'],stable_hits=1)
    arbiter=RuntimeArbiter(PreemptionToken())
    handler.arbiter=arbiter
    ready=handler.observe([(handler.definitions['a'],None)])
    assert [item[0].id for item in ready]==['a']
    request=InterruptRequest('a',InterruptSource.POPUP,1,datetime.now().astimezone())
    assert not arbiter.submit(request,preempt=False)
    assert arbiter.next_request().id=='a' and arbiter.token.pending() is None

def test_new_episode_during_cooldown_is_deferred_not_lost(tmp_path):
    _,definitions,_,handler,_=setup(tmp_path)
    now=[0.0];handler.clock=lambda:now[0];handler.cooldown['a']=2
    handler.observe([(definitions['a'],None)]);episode=handler.episodes['a']
    assert not handler.pending
    now[0]=3;handler.observe([(definitions['a'],None)])
    assert handler.pending['a']==episode
    handler.pending.pop('a')
    handler.observe([(definitions['a'],None)])
    assert handler.pending['a']==episode

def test_task_end_popup_is_cleared_before_scene_verification(tmp_path):
    from shengshu_bot.orchestration.task_runner import TaskRunner
    from shengshu_bot.scenes import SceneObservation
    library,_,active,handler,context=setup(tmp_path)
    active.clear();seen=[]
    class Debug:
        paused=False
        def before_node(self,*_):return False
        def after_node(self,id,*_):
            seen.append(id)
            if id=='task':active.add('a')
            if id=='a3':active.clear()
    class Matcher:
        def recognize(self,*_):
            assert not active
            seen.append('scene')
            return SceneObservation('scene.home',(),False)
    context.debug_controller=Debug();context.scene_matcher=Matcher()
    context.interrupt_drain=lambda:handler.drain(context)
    result=TaskRunner(context,recover_before=False).run(library.resolve('main'))
    assert result.home_verified and seen==['task','a1','a2','a3','scene']

def test_queue_stability_cleanup_and_monitor_failure(tmp_path):
    from shengshu_bot.orchestration.arbiter import RuntimeArbiter
    _,definitions,_,handler,context=setup(tmp_path)
    handler.arbiter=RuntimeArbiter(context.preemption)
    definition=replace(definitions['a'],stable_hits=2)
    handler.observe([(definition,None)]);assert not handler.arbiter.pending()
    handler.observe([(definition,None)]);assert len(handler.arbiter.pending())==1
    handler.observe([]);assert not handler.arbiter.pending()
    handler.monitor_failed('OCR unavailable')
    request=handler.arbiter.next_request()
    assert request and not handler.handle_request(context,request)
    assert context.automation_blocked and not context.device.actions

def test_real_star_core_recipe_runtime_matching():
    # spec 007 US3 OCR 二级化：star-core 现为 [OCR, 模板] all 混合锚点。
    # 模板（标题条）不在场时探针短路、OCR 零调用；模板在场且文字匹配才检出。
    import cv2
    from pathlib import Path
    from shengshu_bot.ocr import FixedOcrService,OcrResult
    definitions=load_interrupts(Path('assets/interrupts'))
    definition=definitions['star-core-full-notice']
    ocr_anchor=next(a for a in definition.anchors if isinstance(a,tuple))[0]
    region=ocr_anchor.data['region']
    assert (region.x,region.y,region.width,region.height)==(182,544,364,49)
    recognizer=PopupRecognizer(VisionEngine())
    recognizer.ocr_service=FixedOcrService(OcrResult('您的星核背包已满，请及时清理',.99))
    # 模板不在场（黑帧）：不检出，且 OCR 未被调用（模板探针先短路）
    assert recognizer.detect(np.zeros((1280,720,3),np.uint8),definitions,('star-core-full-notice',))==[]
    assert recognizer.stats.ocr_runs==0
    # 贴入真实 gate 标题条模板：模板命中 + OCR 文字匹配 -> 检出
    gate=next(a for a in definition.anchors if not isinstance(a,tuple))
    image=cv2.imread(str(gate.file)); gh,gw=image.shape[:2]
    x1,y1,_,_=gate.region.pixels(720,1280)
    screen=np.zeros((1280,720,3),np.uint8)
    screen[y1:y1+gh,x1:x1+gw]=image
    assert recognizer.detect(screen,definitions,('star-core-full-notice',))

def test_popup_invalidates_coordinates_and_does_not_repeat_completed_action(tmp_path):
    import cv2
    from shengshu_bot.workflow.values import ScreenPoint,VariableStore,VariableDefinition,ValueType
    from shengshu_bot.workflow.models import NodeDefinition
    from shengshu_bot.workflow.executor import WorkflowError
    import pytest
    library,definitions,active,handler,context=setup(tmp_path)
    executor=WorkflowExecutor();executor._context=context;executor._task=library.resolve('main')
    context.variables=VariableStore({'point':VariableDefinition('point',ValueType.POINT,ScreenPoint(10,20,0))})
    class Debug:
        paused=False
        def before_node(self,*_):return False
        def after_node(self,id,*_):
            if id=='a3':active.clear()
    context.debug_controller=Debug();handler.observe([(definitions['a'],None)])
    handler.checkpoint(executor)
    with pytest.raises(WorkflowError,match='过期'):executor._point(NodeDefinition('click','click',{'target':{'variable':'point'}},{}))
    assert context.device.actions==[]
    image=np.random.default_rng(12).integers(0,255,(1280,720,3),np.uint8)
    cv2.imwrite(str(tmp_path/'main'/'entry.png'),image[10:40,10:40])
    path=tmp_path/'main'/'task.yaml';raw=yaml.safe_load(path.read_text())
    raw['templates']={'entry':{'file':'entry.png','threshold':.99,'region':{'x':0,'y':0,'width':80,'height':80}}}
    raw['workflows']['main']['steps']=[{'id':'tap','type':'click','target':{'template':'entry'}},{'id':'verify','type':'assert','condition':'matches("entry")'}]
    path.write_text(yaml.safe_dump(raw),encoding='utf-8');library.tasks.pop('main')
    context.device=FakeDevice([image]);original=context.device.tap
    def tap(x,y):
        original(x,y);active.add('a');handler.cooldown.clear();handler.observe([(definitions['a'],None)])
    context.device.tap=tap
    result=WorkflowExecutor().run(library.resolve('main'),context)
    assert result.status==TaskStatus.SUCCESS,result.message
    assert context.device.actions==[('tap',25,25)]

def test_nested_popup_restores_outer_previous_node(tmp_path):
    library,definitions,active,handler,context=setup(tmp_path)
    executor=WorkflowExecutor();executor._context=context;executor._task=library.resolve('main')
    from shengshu_bot.workflow.models import NodeDefinition
    ocr=NodeDefinition('ocr','ocr',{},{});executor._current_node=ocr;executor._previous_node=NodeDefinition('before','noop',{}, {})
    class Debug:
        paused=False
        def before_node(self,*_):return False
        def after_node(self,id,*_):
            if id=='a3':active.clear()
    context.debug_controller=Debug();handler.observe([(definitions['a'],None)])
    handler.checkpoint(executor)
    assert executor._current_node is ocr

def test_wait_budget_freezes_during_popup(tmp_path):
    library,definitions,active,handler,context=setup(tmp_path)
    active.clear()
    class Clock:
        value=0.0
        submitted=False
        def monotonic(self):return self.value
        def sleep(self,seconds):
            self.value+=seconds
            if not self.submitted:
                self.submitted=True;active.add('a');handler.observe([(definitions['a'],None)])
    clock=Clock();handler.clock=clock.monotonic
    class Debug:
        paused=False
        def before_node(self,*_):return False
        def after_node(self,id,*_):
            if id=='a1':clock.value+=30
            if id=='a3':active.clear()
    class Executor(WorkflowExecutor):
        evaluations=[]
        def _evaluate(self,source):
            if source=='ready':
                self.evaluations.append(clock.value)
                return clock.value>=30.5
            return super()._evaluate(source)
    path=tmp_path/'main'/'task.yaml';raw=yaml.safe_load(path.read_text())
    raw['variables']={'ready':{'type':'boolean','default':False}}
    raw['workflows']['main']['steps']=[{'id':'wait','type':'wait-until','condition':'ready','timeout_seconds':1,'poll_interval_seconds':.5}]
    path.write_text(yaml.safe_dump(raw),encoding='utf-8');library.tasks.pop('main',None)
    context.debug_controller=Debug()
    result=Executor(clock).run(library.resolve('main'),context)
    assert result.status==TaskStatus.SUCCESS,result.message
    assert context.interrupt_seconds==30 and clock.value>=30.5
    assert Executor.evaluations==[0.0,30.5]

def test_wait_checks_now_and_once_more_after_crossing_deadline(tmp_path):
    library,_,active,_,context=setup(tmp_path);active.clear()
    class Clock:
        value=0.0
        def monotonic(self):return self.value
        def sleep(self,seconds):self.value+=seconds+.01
    clock=Clock()
    class Executor(WorkflowExecutor):
        evaluations=[]
        def _evaluate(self,source):
            if source=='ready':
                self.evaluations.append(clock.value)
                return clock.value>1
            return super()._evaluate(source)
    path=tmp_path/'main'/'task.yaml';raw=yaml.safe_load(path.read_text())
    raw['variables']={'ready':{'type':'boolean','default':False}}
    raw['workflows']['main']['steps']=[{'id':'wait','type':'wait-until','condition':'ready','timeout_seconds':1,'poll_interval_seconds':1}]
    path.write_text(yaml.safe_dump(raw),encoding='utf-8');library.tasks.pop('main',None)
    result=Executor(clock).run(library.resolve('main'),context)
    assert result.status==TaskStatus.SUCCESS,result.message
    assert Executor.evaluations[0]==0 and Executor.evaluations[-1]>1

def test_chain_timeout_and_monitor_failure_fail_closed(tmp_path):
    library,definitions,active,handler,context=setup(tmp_path)
    handler.chain_timeout_seconds=120
    now=[0.0];handler.clock=lambda:now[0]
    class Debug:
        paused=False
        def before_node(self,*_):return False
        def after_node(self,id,*_):
            if id=='a1':now[0]=121
    context.debug_controller=Debug();handler.observe([(definitions['a'],None)])
    result=WorkflowExecutor().run(library.resolve('main'),context)
    assert result.status==TaskStatus.FAILED and '弹窗链' in result.message
    handler.error='device offline'
    result=WorkflowExecutor().run(library.resolve('main'),context)
    assert result.status==TaskStatus.FAILED and '检测失败' in result.message
    assert not context.device.actions


def test_sleep_stops_when_checkpoint_uses_remaining_time(tmp_path):
    _,_,_,_,context=setup(tmp_path)
    class Clock:
        value=0.0
        sleeps=[]
        def monotonic(self): return self.value
        def sleep(self,seconds): self.sleeps.append(seconds);self.value+=seconds
    clock=Clock();executor=WorkflowExecutor(clock);executor._context=context
    context.interrupt_checkpoint=lambda _:setattr(clock,'value',1.0)
    executor._sleep(0.5)
    assert clock.sleeps==[]


def test_self_contained_popup_any_all_anchors_and_legacy_rejection(tmp_path):
    import cv2
    import pytest
    from shengshu_bot.vision import MatchResult
    from shengshu_bot.workbench.popup_documents import PopupDocumentService
    root=tmp_path/'interrupts';service=PopupDocumentService(root,tmp_path/'tasks');service.create('notice','提示弹窗')
    folder=root/'notice'/'anchors';folder.mkdir();image=np.zeros((10,10,3),np.uint8)
    cv2.imwrite(str(folder/'a.png'),image);cv2.imwrite(str(folder/'b.png'),image)
    props=service.properties('notice');raw={**props['raw'],'workflow':'main','anchors':[{'file':'anchors/a.png','threshold':.9},{'file':'anchors/b.png','threshold':.9}]}
    service.save_properties('notice',props['revision'],raw)
    definitions=load_interrupts(root);definition=definitions['notice']
    class Vision:
        hits={'notice:0'}
        def match(self,_screen,spec,screen_revision=-1):return MatchResult(spec.name,.95,(1,1),(0,0,2,2),spec.state,screen_revision=screen_revision) if spec.name in self.hits else None
    recognizer=PopupRecognizer(Vision())
    assert recognizer.detect(image,definitions,('notice',))==[]
    raw=service.properties('notice');updated={**raw['raw'],'anchor_mode':'any'};service.save_properties('notice',raw['revision'],updated)
    assert PopupRecognizer(Vision()).detect(image,load_interrupts(root),('notice',))
    legacy=root/'legacy';legacy.mkdir();(legacy/'interrupt.yaml').write_text(yaml.safe_dump({'schema_version':2,'id':'legacy','task':'main','workflow':'main','detection':{'file':'a.png'}}),encoding='utf-8')
    assert 'legacy' not in load_interrupts(root)

def test_detect_propagates_frame_revision_to_template_matches(tmp_path):
    import cv2
    from shengshu_bot.vision import MatchResult
    from shengshu_bot.workbench.popup_documents import PopupDocumentService
    root=tmp_path/'interrupts';service=PopupDocumentService(root,tmp_path/'tasks');service.create('notice','提示弹窗')
    folder=root/'notice'/'anchors';folder.mkdir();image=np.zeros((10,10,3),np.uint8);cv2.imwrite(str(folder/'a.png'),image)
    props=service.properties('notice');raw={**props['raw'],'workflow':'main','anchors':[{'file':'anchors/a.png','threshold':.9}]}
    service.save_properties('notice',props['revision'],raw)
    definitions=load_interrupts(root)
    class Vision:
        def match(self,_screen,spec,screen_revision=-1):return MatchResult(spec.name,.95,(1,1),(0,0,2,2),spec.state,screen_revision=screen_revision)
    found=PopupRecognizer(Vision()).detect(image,definitions,('notice',),frame_revision=42)
    assert found and found[0][1].screen_revision==42
    assert PopupRecognizer(Vision()).detect(image,definitions,('notice',))[0][1].screen_revision==-1


class _VerifyRecognizer:
    """脚本化：前 present_for 次 detect 返回弹窗 a 在场，之后返回空（模拟处理后是否真关闭）。"""
    def __init__(self,present_for):
        self.present_for=present_for;self.calls=0
    def detect(self,screen,definitions,enabled,**kwargs):
        self.calls+=1
        if 'a' in enabled and self.calls<=self.present_for:
            return [(definitions['a'],None)]
        return []

def test_post_handle_verifies_popup_closed_after_success(tmp_path):
    library,definitions,active,handler,context=setup(tmp_path)
    handler.recognizer=_VerifyRecognizer(present_for=1)  # confirm 在场，处理后首次 verify 即空
    invoked=[]
    assert handler._handle(context,'a',lambda d: invoked.append(d.id),handler.clock()) is True
    assert invoked==['a']  # 首次处理即真关闭，无重试

def test_post_handle_retries_invocation_until_verified_closed(tmp_path):
    library,definitions,active,handler,context=setup(tmp_path)
    # confirm(call1) + 前两次 verify(call2,3) 在场，第三次 verify(call4) 空
    handler.recognizer=_VerifyRecognizer(present_for=3)
    invoked=[]
    assert handler._handle(context,'a',lambda d: invoked.append(d.id),handler.clock()) is True
    assert invoked==['a','a','a']  # 首次 + 2 次同 episode 重试，不退回"下一拍重新全流程"

def test_post_handle_fail_closed_when_popup_never_closes(tmp_path):
    import pytest
    from shengshu_bot.workflow.executor import WorkflowError
    library,definitions,active,handler,context=setup(tmp_path)
    handler.recognizer=_VerifyRecognizer(present_for=999)
    invoked=[]
    with pytest.raises(WorkflowError,match='仍在场|未关闭'):
        handler._handle(context,'a',lambda d: invoked.append(d.id),handler.clock())
    assert invoked==['a','a','a']  # 用尽次数即停止，不再无限空转
    assert context.automation_blocked

def test_stackable_popup_drains_every_instance_before_success(tmp_path):
    """同类堆叠（积压红包）：每次 invoke 消一个、露出下一个，持续处理到清空，不受 3 次上限误判。"""
    library,definitions,active,handler,context=setup(tmp_path)
    handler.definitions['a']=replace(definitions['a'],stackable=True)
    handler.recognizer=_VerifyRecognizer(present_for=6)  # confirm + 5 个后续实例
    invoked=[]
    assert handler._handle(context,'a',lambda d: invoked.append(d.id),handler.clock()) is True
    assert invoked==['a']*6  # 6 个实例全部处理
    assert not context.automation_blocked

def test_stackable_popup_fail_closed_when_instances_never_end(tmp_path):
    """stackable 也有硬上限：实例数异常无限增加、超过上限仍 fail-closed。"""
    import pytest
    from shengshu_bot.workflow.executor import WorkflowError
    from shengshu_bot.orchestration.popup_handler import STACKABLE_MAX_INSTANCES
    library,definitions,active,handler,context=setup(tmp_path)
    handler.definitions['a']=replace(definitions['a'],stackable=True)
    handler.recognizer=_VerifyRecognizer(present_for=9999)
    invoked=[]
    with pytest.raises(WorkflowError,match='堆叠|实例|上限'):
        handler._handle(context,'a',lambda d: invoked.append(d.id),handler.clock())
    assert len(invoked)==STACKABLE_MAX_INSTANCES
    assert context.automation_blocked

def test_stackable_popup_per_instance_timeout_is_not_cumulative(tmp_path):
    """积压红包逐个领取：单实例都很快（5s），但累计超过单实例 timeout（60s）不应被误杀；
    整批只由 chain_timeout（180s）与实例上限（50）约束。"""
    library,definitions,active,handler,context=setup(tmp_path)
    handler.definitions['a']=replace(definitions['a'],stackable=True)  # timeout_seconds 默认 60
    instances=20
    handler.recognizer=_VerifyRecognizer(present_for=instances)
    class Clock:
        def __init__(self):self.value=0.0
        def monotonic(self):return self.value
    clock=Clock();handler.clock=clock.monotonic
    invoked=[]
    def invoke(_):
        invoked.append('a')
        clock.value+=5.0  # 每个实例处理 5s（< 单实例 timeout 60s），20 个累计 100s
    assert handler._handle(context,'a',invoke,handler.clock()) is True
    assert len(invoked)==instances  # 未在 60s 被误杀，20 个全部处理
    assert not context.automation_blocked


# ---- M3 超时语义：单弹窗 timeout 按有效处理时间，嵌套挂起暂停 ----

def test_processing_timer_pause_resume_reset():
    now=[0.0]; timer=_ProcessingTimer(lambda: now[0], 0.0)
    now[0]=10.0
    assert timer.active_seconds(10.0)==10.0
    timer.pause(10.0)
    now[0]=60.0
    assert timer.active_seconds(60.0)==10.0   # 挂起期间不累计
    timer.resume(60.0)
    now[0]=65.0
    assert timer.active_seconds(65.0)==15.0
    timer.reset(65.0)
    assert timer.active_seconds(65.0)==0.0
    now[0]=70.0
    assert timer.active_seconds(70.0)==5.0

def test_outer_timeout_excludes_nested_inner_time(tmp_path):
    """outer 处理期间 inner 弹窗耗时 50s，outer timeout=10s 不应触发（inner 挂起暂停）。"""
    library,definitions,active,handler,context=setup(tmp_path)
    handler.definitions['a']=replace(definitions['a'],timeout_seconds=10)
    class Clock:
        value=0.0
        def monotonic(self):return self.value
    clock=Clock();handler.clock=clock.monotonic;handler.sleep=lambda _:None
    seen=[]
    class Debug:
        paused=False
        def before_node(self,*_):return False
        def after_node(self,id,*_):
            seen.append(id)
            if id=='a1':active.add('b');handler.observe([(definitions['b'],None)])
            if id=='b4':clock.value+=50.0   # inner 处理耗 50s，outer 此时挂起
            if id=='b6':active.discard('b')
            if id=='a3':active.discard('a')
    context.debug_controller=Debug();handler.observe([(definitions['a'],None)])
    result=WorkflowExecutor().run(library.resolve('main'),context)
    assert result.status==TaskStatus.SUCCESS,result.message
    assert seen==['a1','b4','b5','b6','a2','a3','task']

def test_outer_active_time_over_timeout_still_fails(tmp_path):
    """无嵌套时 outer 自己处理超 timeout 仍须失败（有效计时正确）。"""
    library,definitions,active,handler,context=setup(tmp_path)
    handler.definitions['a']=replace(definitions['a'],timeout_seconds=10)
    class Clock:
        value=0.0
        def monotonic(self):return self.value
    clock=Clock();handler.clock=clock.monotonic;handler.sleep=lambda _:None
    class Debug:
        paused=False
        def before_node(self,*_):return False
        def after_node(self,id,*_):
            if id=='a2':clock.value+=11.0   # a 自身处理超 10s
            if id=='a3':active.discard('a')
    context.debug_controller=Debug();handler.observe([(definitions['a'],None)])
    result=WorkflowExecutor().run(library.resolve('main'),context)
    assert result.status==TaskStatus.FAILED and '超时' in result.message
    assert not handler.stack


def test_nrd_recipe_replay_real_assets():
    """真实素材回放（spec 007 M5）：normal-readpacket-draw 真实配方在自洽帧序列上
    A 弹窗在场(红包按钮可点) → B 点按钮后界面切换(close 出现、按钮消失) → C 关闭回主城，
    每个节点的成功条件按预期翻转。不依赖真机弹窗自然出现，确定性验证配方(阈值/region/条件)自洽。"""
    import cv2
    from pathlib import Path
    from shengshu_bot.workflow.executor import _template_spec
    definitions=load_interrupts(Path('assets/interrupts'))
    definition=definitions['normal-readpacket-draw'];handler=definition.handler
    anchor=definition.anchors[0]
    btn=_template_spec(handler,'normal-redpacket-btn')
    close=_template_spec(handler,'close-btn')
    def build_frame(*specs):
        screen=np.zeros((1280,720,3),np.uint8)
        for spec in specs:
            img=cv2.imread(str(spec.file));ih,iw=img.shape[:2]
            x1,y1,x2,y2=spec.region.pixels(720,1280)
            rh,rw=y2-y1,x2-x1
            if ih>rh or iw>rw:img=cv2.resize(img,(min(iw,rw),min(ih,rh)))
            ih,iw=img.shape[:2]
            screen[y1:y1+ih,x1:x1+iw]=img
        return screen
    fA=build_frame(anchor,btn)   # 弹窗在场，红包按钮可点
    fB=build_frame(close)        # 点按钮后界面切换：按钮消失、close 出现
    fC=build_frame()             # 关闭后回主城，无弹窗
    recognizer=PopupRecognizer(VisionEngine());vision=VisionEngine()
    # 检测：A 弹窗在场检出，C 不检出
    assert [item[0].id for item in recognizer.detect(fA,definitions,('normal-readpacket-draw',))]==['normal-readpacket-draw']
    assert recognizer.detect(fC,definitions,('normal-readpacket-draw',))==[]
    # click 节点 success_condition `not matches(normal-redpacket-btn)`：A 按钮在→未满足，B 按钮消失→满足
    assert vision.match(fA,btn) is not None
    assert vision.match(fB,btn) is None
    # wait-until `matches(close-btn)`：A 无 close→等待，B close 出现→成立
    assert vision.match(fA,close) is None
    assert vision.match(fB,close) is not None
    # click-close success_condition `not matches(close-btn)`：B close 在→未满足，C 无 close→满足（弹窗已关闭）
    assert vision.match(fC,close) is None
    print("NRD REPLAY OK")

