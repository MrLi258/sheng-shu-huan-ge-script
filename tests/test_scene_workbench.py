import yaml
import pytest
from shengshu_bot.workbench.scene_documents import SceneDocumentService
from shengshu_bot.workbench.documents import ConflictError


def test_scene_created_without_capture_and_properties_clear_binding(tmp_path):
    service=SceneDocumentService(tmp_path/'scenes',tmp_path/'tasks')
    service.create('scene.home','主页')
    doc=service.create('scene.daily','日常活动')
    assert doc.raw['workflows']['main']['steps']==[]
    prop=service.properties('scene.daily')
    updated={**prop['raw'],'parent':'scene.home','return_workflow':'main','name':'日常页面'}
    saved=service.save_properties('scene.daily',prop['revision'],updated)
    assert saved['raw']['name']=='日常页面'
    cleared=service.save_properties('scene.daily',saved['revision'],{**saved['raw'],'return_workflow':None})
    assert 'return_workflow' not in cleared['raw']
    assert service.list_scenes()[0]['draft']
    with pytest.raises(ConflictError):service.save_properties('scene.daily',prop['revision'],updated)
    with pytest.raises(ValueError,match='主页'):
        home=service.properties('scene.home')
        service.preview_properties('scene.home',home['revision'],{**home['raw'],'parent':'scene.daily'})
    with pytest.raises(ValueError):service.validate_routes()

def test_scene_documents_share_atomic_history_and_revision(tmp_path):
    root=tmp_path/'scenes'/'home'/'dungeon';root.mkdir(parents=True)
    manifest={'schema_version':2,'id':'scene.home.dungeon','name':'副本','parent':'scene.home','return_workflow':'back','anchors':[]}
    (root/'scene.yaml').write_text(yaml.safe_dump(manifest),encoding='utf-8')
    service=SceneDocumentService(tmp_path/'scenes',tmp_path/'tasks')
    doc=service.create(manifest['id'])
    assert set(doc.raw['workflows'])=={'main','back'}
    doc.raw['workflows']['back']['steps']=[{'id':'return','type':'noop'}]
    preview=service.preview(doc.task_id,doc.revision,yaml.safe_dump(doc.raw))
    saved=service.commit(doc.task_id,doc.revision,preview.yaml_text,{})
    assert saved.raw['workflows']['back']['steps'][0]['id']=='return'
    assert list((root/'.history').glob('*/workflows.yaml'))
    assert not (root/'task.yaml').exists()
    with pytest.raises(ConflictError):service.commit(doc.task_id,doc.revision,preview.yaml_text,{})
    del saved.raw['workflows']['back']
    with pytest.raises(ValueError,match='仍引用'):service.preview(doc.task_id,saved.revision,yaml.safe_dump(saved.raw))
    with pytest.raises(ValueError):service.load('scene...escape')
    assert service.list_scenes()[0]['draft']

def test_recovery_confirms_every_parent_and_dry_run_never_claims_recovery(tmp_path):
    import numpy as np
    from shengshu_bot.device import FakeDevice
    from shengshu_bot.runtime import TaskContext,RunMode,PreemptionRequested
    from shengshu_bot.vision import VisionEngine
    from shengshu_bot.scenes import SceneCatalog,SceneDefinition,SceneCandidate,SceneObservation,SceneRecoveryManager
    from types import SimpleNamespace
    route=SimpleNamespace(workflows={'back':object()})
    catalog=SceneCatalog({'scene.home':SceneDefinition('scene.home','主页',None,()),'scene.parent':SceneDefinition('scene.parent','父','scene.home',(),'back',route),'scene.child':SceneDefinition('scene.child','子','scene.parent',(),'back',route)})
    class Matcher:
        def __init__(self,ids):self.catalog=catalog;self.ids=iter(ids)
        def recognize(self,*_):
            id=next(self.ids);return SceneObservation(id,(SceneCandidate(id,1,(id,)),),False)
    context=TaskContext(FakeDevice([np.zeros((1280,720,3),np.uint8)]),VisionEngine(),RunMode.EXECUTE,720,1280,.1,[],tmp_path)
    seen=[]
    drains=[];context.interrupt_drain=lambda:drains.append(context.frame.get('popup_stage'))
    recovery=SceneRecoveryManager(Matcher(['scene.child','scene.parent','scene.home']),lambda s,_:(seen.append(s.id) or True))
    assert recovery.ensure_home(context) and seen==['scene.child','scene.parent'] and drains==['scene-recovery']*3
    assert not SceneRecoveryManager(Matcher(['scene.child','scene.home']),lambda *_:True).ensure_home(context)
    context.mode=RunMode.DRY_RUN;seen.clear()
    assert not SceneRecoveryManager(Matcher(['scene.child']),lambda s,_:seen.append(s.id)).ensure_home(context)
    assert not seen
    context.mode=RunMode.EXECUTE
    def stop(*_):context.preemption.request('user-stop',1000000);return True
    with pytest.raises(PreemptionRequested):SceneRecoveryManager(Matcher(['scene.child']),stop).ensure_home(context)
