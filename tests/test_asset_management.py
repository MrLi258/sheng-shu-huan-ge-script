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


def test_referenced_template_geometry_preview_and_commit(tmp_path):
    client,image=client_image(tmp_path)
    capture(client,image)
    service=TaskDocumentService(tmp_path/'tasks');doc=service.load('demo');raw=doc.raw
    raw['workflows']['main']['steps']=[{'id':'tap','type':'click','target':{'template':'entry'}}]
    service.commit('demo',doc.revision,yaml.safe_dump(raw),{})
    root=tmp_path/'tasks/demo';path=root/'states/entry.png';before=path.read_bytes()
    request={'operation':'template-geometry','file':'states/entry.png','target_type':'workflow-template','template_id':'entry','screen_image':image,'template_rect':[50,60,100,120],'region':{'x':40,'y':50,'width':100,'height':100},'threshold':.97}
    preview=client.post('/api/v1/assets/task/demo/preview',json=request)
    assert preview.status_code==200,preview.text
    assert path.read_bytes()==before
    assert preview.json()['geometry']['affected_templates']==['entry']
    result=client.post('/api/v1/assets/task/demo/commit',json={'confirmed':True,'preview_token':preview.json()['preview_token']})
    assert result.status_code==200,result.text
    saved=service.load('demo').raw
    assert saved['templates']['entry']['region']==request['region']
    assert saved['templates']['entry']['threshold']==.97
    assert saved['workflows']['main']['steps'][0]['target']['template']=='entry'
    assert path.read_bytes()!=before


def test_popup_anchor_geometry_uses_popup_validation(tmp_path):
    client,image=client_image(tmp_path)
    popup_id='geometry-'+str(abs(hash(str(tmp_path))))
    assert client.post(f'/api/v1/popups/{popup_id}/document',json={'name':'提示弹窗'}).status_code==200
    preview=client.post('/api/v1/capture/popup-anchor/preview',json={'kind':'popup','popup':popup_id,'image':image,'capture':{'anchor_id':'entry','template_rect':[10,20,40,60]}})
    assert preview.status_code==200,preview.text
    assert client.post('/api/v1/capture/commit',json={'preview_token':preview.json()['preview_token']}).status_code==200
    props=client.get(f'/api/v1/popups/{popup_id}/properties').json();props['raw'].update(workflow='main',anchors=[{'file':'anchors/entry.png','threshold':.9}])
    proposal=client.post(f'/api/v1/popups/{popup_id}/properties/preview',json={'source_revision':props['revision'],'raw':props['raw']})
    assert proposal.status_code==200,proposal.text
    assert client.put(f'/api/v1/popups/{popup_id}/properties',json={'source_revision':props['revision'],'raw':props['raw'],'preview_token':proposal.json()['preview_token'],'confirmed':True}).status_code==200
    request={'operation':'template-geometry','file':'anchors/entry.png','target_type':'anchor','threshold':.97,'region':{'x':0,'y':0,'width':100,'height':100}}
    result=change(client,request,'popup',popup_id)
    assert result.status_code==200,result.text
    assert client.get(f'/api/v1/popups/{popup_id}/properties').json()['raw']['anchors'][0]['region']==request['region']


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

def test_ocr_recipe_search_region_roundtrip(tmp_path):
    client,image=client_image(tmp_path)
    # ocr-region 采集创建合法配方 count
    result=client.post('/api/v1/capture/ocr-region/preview',json={'kind':'task','task':'demo','image':image,'capture':{'recipe_id':'count','region':[10,20,40,60]}})
    assert result.status_code==200,result.text
    assert client.post('/api/v1/capture/commit',json={'preview_token':result.json()['preview_token']}).status_code==200
    assets=client.get('/api/v1/assets/task/demo').json()
    item=next(x for x in assets['items'] if x['file']=='ocr/count.yaml')
    assert item['recipe'].get('search_region') is None
    # 写入搜索区域：list 带出、配方顶层落盘
    sr={'x':0,'y':100,'width':720,'height':200}
    r=change(client,{'operation':'ocr-parameters','file':'ocr/count.yaml','parameters':{'search_region':sr}})
    assert r.status_code==200,r.text
    assets=client.get('/api/v1/assets/task/demo').json()
    item=next(x for x in assets['items'] if x['file']=='ocr/count.yaml')
    assert item['recipe']['search_region']==sr
    recipe_path=tmp_path/'tasks/demo/ocr/count.yaml'
    assert yaml.safe_load(recipe_path.read_text(encoding='utf-8'))['search_region']==sr
    # search_region=None 删除
    r=change(client,{'operation':'ocr-parameters','file':'ocr/count.yaml','parameters':{'search_region':None}})
    assert r.status_code==200,r.text
    assert 'search_region' not in yaml.safe_load(recipe_path.read_text(encoding='utf-8'))


def test_recognize_ocr_recipe_search_region_semantics(tmp_path, monkeypatch):
    class FakeBox:
        def __init__(self, bounds, text, confidence):
            self.bounds = bounds; self.text = text; self.confidence = confidence

    class _Result:
        text = '碎片'; confidence = 0.99

    class FakeOcr:
        def __init__(self, *args, **kwargs):
            pass

        def detect_boxes(self, screen, region, preprocess, minimum):
            return [FakeBox((418, 1108, 470, 1145), '碎片', 0.99),
                    FakeBox((560, 1108, 612, 1145), '熔炼', 0.99)]

        def recognize(self, screen, region, preprocess):
            return _Result()

    import shengshu_bot.ocr as ocr_pkg
    monkeypatch.setattr(ocr_pkg, 'RapidOcrService', FakeOcr)
    client, image = client_image(tmp_path)
    root = tmp_path / 'tasks' / 'demo'
    (root / 'ocr').mkdir(parents=True, exist_ok=True)
    recipe = """schema_version: 2
id: smelt
name: smelt OCR
screen: {width: 720, height: 1280}
variables:
  raw: {type: string, default: ''}
  confidence: {type: float, default: 0.0}
  accepted: {type: boolean, default: false}
  matched: {type: boolean, default: false}
templates: {}
workflows:
  main:
    steps:
    - id: read-smelt
      type: ocr
      region: {x: 438, y: 1110, width: 93, height: 37}
      output: raw
      confidence_output: confidence
      accepted_output: accepted
      minimum_confidence: 0.8
    - id: rx
      type: regex
      input: raw
      pattern: (熔\s*炼)
      matched_output: matched
search_region: {x: 418, y: 1100, width: 267, height: 59}
"""
    (root / 'ocr' / 'smelt.yaml').write_text(recipe, encoding='utf-8')
    target = {'type': 'ocr-recipe', 'id': 'smelt', 'file': 'ocr/smelt.yaml'}
    r1 = client.post('/api/v1/recognize', json={'task': 'demo', 'image': image, 'target': target})
    assert r1.status_code == 200, r1.text
    o1 = r1.json()['ocr']
    assert o1['matched'] is True and o1['text'] == '熔炼'
    r2 = client.post('/api/v1/recognize', json={'task': 'demo', 'image': image, 'search_region': None, 'target': target})
    assert r2.status_code == 200, r2.text
    assert r2.json()['ocr']['matched'] is False
