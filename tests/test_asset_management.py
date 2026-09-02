import copy
import json
import os
import pytest
import yaml
from test_workbench_capture import client_image
from shengshu_bot.workbench.documents import TaskDocumentService


def capture(client,image,kind='task',id='demo',name='entry'):
    mode='scene-anchor' if kind=='scene' else 'task-template'
    result=client.post('/api/v1/capture/'+mode+'/preview',json={'kind':kind,'task':id,'scene':id,'image':image,'capture':{'template_id':name,'anchor_id':name,'template_rect':[10,20,40,60]}})
    assert result.status_code==200,result.text
    result=client.post('/api/v1/capture/commit',json={'preview_token':result.json()['preview_token']})
    assert result.status_code==200,result.text
    return result.json()


def change(client,request,kind='task',id='demo'):
    base=f'/api/v1/assets/{kind}/{id}'
    preview=client.post(base+'/preview',json=request)
    if preview.status_code!=200:return preview
    return client.post(base+'/commit',json={'confirmed':True,'preview_token':preview.json()['preview_token']})


def test_semantic_rename_references_aliases_and_copy(tmp_path):
    client,image=client_image(tmp_path);capture(client,image)
    service=TaskDocumentService(tmp_path/'tasks');doc=service.load('demo');raw=doc.raw
    raw['templates']['alias']=copy.deepcopy(raw['templates']['entry'])
    raw['variables']={'entry':{'type':'string','default':'entry'}}
    raw['workflows']['main']['steps']=[{'id':'entry','type':'if','condition':'matches("entry") and count(\'entry\') > 0','then':[{'id':'tap','type':'click','target':{'template':'alias'}}],'else':[]},{'id':'text','type':'set','variable':'entry','value':'"entry"'}]
    service.commit('demo',doc.revision,yaml.safe_dump(raw),{})
    other=service.duplicate('demo','other','其他');before_other=(tmp_path/'tasks/other/task.yaml').read_bytes()
    assets=client.get('/api/v1/assets/task/demo').json();file=assets['items'][0]['file']
    assert {r['node_id'] for r in assets['items'][0]['references']}=={'entry','tap'}
    for operation in ('delete','unregister'):
        assert change(client,{'operation':operation,'file':file,'parameters':{'threshold':.5}}).status_code==422
    assert change(client,{'operation':'parameters','file':file,'parameters':{'threshold':.5}}).status_code==200
    assert service.load('demo').raw['templates']['entry']['threshold']==.5
    changed=change(client,{'operation':'rename','file':file,'template_id':'entry','new_id':'renamed'})
    assert changed.status_code==200,changed.text
    saved=service.load('demo').raw
    assert saved['workflows']['main']['steps'][0]['condition']=='matches("renamed") and count("renamed") > 0'
    assert saved['workflows']['main']['steps'][0]['id']=='entry'
    assert saved['workflows']['main']['steps'][1]['value']=='"entry"'
    assert saved['variables']['entry']['default']=='entry'
    assert (tmp_path/'tasks/other/task.yaml').read_bytes()==before_other
    assert change(client,{'operation':'save-as','file':file,'new_id':'copy'}).status_code==200
    copyfile=str((__import__('pathlib').Path(file).parent/'copy.png').as_posix())
    assert change(client,{'operation':'parameters','file':copyfile,'parameters':{'threshold':.5}}).status_code==200
    assert change(client,{'operation':'delete','file':copyfile}).status_code==200
    assert (tmp_path/'tasks/demo'/file).exists()


def test_capture_and_document_old_writers_cannot_bypass_reference_guard(tmp_path):
    client,image=client_image(tmp_path);capture(client,image)
    service=TaskDocumentService(tmp_path/'tasks');doc=service.load('demo');raw=doc.raw
    raw['workflows']['main']['steps']=[{'id':'tap','type':'click','target':{'template':'entry'}}]
    service.commit('demo',doc.revision,yaml.safe_dump(raw),{})
    response=client.post('/api/v1/capture/task-template/preview',json={'task':'demo','image':image,'capture':{'template_id':'entry','template_rect':[10,20,40,60]}})
    assert response.status_code==400 and '另存' in response.json()['message']
    doc=service.load('demo');doc.raw['templates']['entry']['threshold']=.4
    response=client.post('/api/v1/tasks/demo/preview',json={'source_revision':doc.revision,'yaml_text':yaml.safe_dump(doc.raw)})
    assert response.status_code==200
    assert client.request('DELETE','/api/v1/tasks/demo/assets',json={'file':'states/entry.png'}).status_code==409


def test_scene_creation_pending_anchor_bind_and_ocr_recipe_only(tmp_path):
    client,image=client_image(tmp_path)
    assert client.post('/api/v1/scenes/scene.home/document',json={'name':'主页'}).status_code==200
    capture(client,image,'scene','scene.home','title')
    props=client.get('/api/v1/scenes/scene.home/properties').json()
    assert props['raw']['anchors']==[]
    props['raw']['anchors']=[{'file':'anchors/title.png','threshold':.86}]
    preview=client.post('/api/v1/scenes/scene.home/properties/preview',json={'source_revision':props['revision'],'raw':props['raw']}).json()
    result=client.put('/api/v1/scenes/scene.home/properties',json={'source_revision':props['revision'],'raw':preview['raw'],'preview_token':preview['preview_token'],'confirmed':True})
    assert result.status_code==200,result.text
    assert change(client,{'operation':'delete','file':'anchors/title.png'},'scene','scene.home').status_code==422
    assert len(client.get('/api/v1/scenes').json())==1
    assert client.post('/api/v1/scenes/validate-routes',json={}).status_code==200
    capture(client,image,'scene','scene.home','second-title')
    doc=client.get('/api/v1/scenes/scene.home/document').json()
    result=client.post('/api/v1/capture/ocr-region/preview',json={'kind':'scene','scene':'scene.home','image':image,'capture':{'recipe_id':'count','region':[10,20,40,60]}})
    assert result.status_code==200,result.text
    assert client.post('/api/v1/capture/commit',json={'preview_token':result.json()['preview_token']}).status_code==200
    assert client.get('/api/v1/scenes/scene.home/document').json()['yaml_text']==doc['yaml_text']


def test_stale_preview_run_occupancy_and_rollback(tmp_path,monkeypatch):
    client,image=client_image(tmp_path);capture(client,image)
    assets=client.app.state.assets;file='states/entry.png'
    request={'operation':'rename','file':file,'template_id':'entry','new_id':'renamed'}
    preview=client.post('/api/v1/assets/task/demo/preview',json=request).json()
    assert change(client,{'operation':'metadata','file':file,'name':'新名称'}).status_code==200
    assert client.post('/api/v1/assets/task/demo/commit',json={'confirmed':True,'preview_token':preview['preview_token']}).status_code==409
    assets.busy=lambda kind,id,file=None:id=='demo'
    assert change(client,request).status_code==409
    assert change(client,{'operation':'metadata','file':file,'name':'运行中改显示名'}).status_code==200
    assets.busy=lambda *_:False
    root=tmp_path/'tasks/demo';before=(root/'task.yaml').read_bytes();image_before=(root/file).read_bytes()
    original=os.replace
    def fail(source,target):
        if str(target).endswith('assets.metadata.json'):raise OSError('simulated disk failure')
        return original(source,target)
    monkeypatch.setattr('shengshu_bot.workbench.assets.os.replace',fail)
    with pytest.raises(OSError):assets.commit('task','demo',{'operation':'save-as','file':file,'new_id':'copy'},assets.fingerprint())
    assert (root/'task.yaml').read_bytes()==before and (root/file).read_bytes()==image_before
    assert not (root/'states/copy.png').exists()


def test_dynamic_references_block_rename_and_ocr_sources_protect_recipe(tmp_path):
    client,image=client_image(tmp_path);capture(client,image)
    service=TaskDocumentService(tmp_path/'tasks');doc=service.load('demo');raw=doc.raw
    raw['variables']={'template_name':{'type':'string','default':'entry'}}
    raw['workflows']['main']['steps']=[{'id':'dynamic','type':'if','condition':'matches(template_name)','then':[],'else':[]}]
    service.commit('demo',doc.revision,yaml.safe_dump(raw),{})
    assert change(client,{'operation':'rename','file':'states/entry.png','template_id':'entry','new_id':'renamed'}).status_code==422
    root=tmp_path/'tasks/demo';(root/'ocr').mkdir();(root/'ocr/count.yaml').write_text('id: count',encoding='utf-8')
    (root/'task.workflow.json').write_text(json.dumps({'nodes':{'dynamic':{'ocr_recipe':'count'}}}),encoding='utf-8')
    assert change(client,{'operation':'delete','file':'ocr/count.yaml'}).status_code==422


def test_paused_fake_device_holds_assets_but_allows_unrelated_owner(tmp_path):
    import time
    import numpy as np
    from fastapi.testclient import TestClient
    from shengshu_bot.workbench.server import create_app
    from shengshu_bot.device import FakeDevice
    from shengshu_bot.runtime import TaskContext,RunMode
    from shengshu_bot.vision import VisionEngine
    client,image=client_image(tmp_path);capture(client,image)
    service=TaskDocumentService(tmp_path/'tasks');doc=service.load('demo');raw=doc.raw
    raw['workflows']['main']['steps']=[{'id':'pause','type':'noop'}]
    service.commit('demo',doc.revision,yaml.safe_dump(raw),{})
    service.duplicate('demo','unrelated','其他任务')
    device=FakeDevice([np.zeros((1280,720,3),dtype=np.uint8)])
    def context(mode=RunMode.DRY_RUN):return TaskContext(device,VisionEngine(),mode,720,1280,.01,[],tmp_path/'failures')
    app=create_app(client.app.state.config,token='secret',context_factory=context)
    with TestClient(app,headers={'X-Workbench-Token':'secret'}) as active:
        start=active.post('/api/v1/runs',json={'task':'demo','mode':'dry-run','as_workflow':True,'breakpoints':['pause']})
        assert start.status_code==200,start.text
        run=start.json()['id']
        for _ in range(100):
            state=active.get('/api/v1/runs/'+run).json()
            if state['status']=='paused':break
            time.sleep(.01)
        assert state['status']=='paused'
        request={'operation':'rename','file':'states/entry.png','template_id':'entry','new_id':'new-entry'}
        assert change(active,request).status_code==409
        (tmp_path/'tasks/demo/unused.png').write_bytes((tmp_path/'tasks/demo/states/entry.png').read_bytes())
        assert change(active,{'operation':'delete','file':'unused.png'}).status_code==200
        assert change(active,request,id='unrelated').status_code==200
        assert change(active,{'operation':'metadata','file':'states/entry.png','name':'仅显示名称'}).status_code==200
        assert active.post('/api/v1/runs/'+run+'/stop',json={}).status_code==200
    assert device.actions==[]
