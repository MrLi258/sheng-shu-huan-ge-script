import base64
import cv2
import numpy as np
import pytest
import yaml
from fastapi.testclient import TestClient
from shengshu_bot.config import AppConfig
from shengshu_bot.runtime import RunMode
from shengshu_bot.workbench.server import create_app
from shengshu_bot.workbench.documents import TaskDocumentService


def client_image(tmp_path):
    config=AppConfig('fake','adb',720,1280,'game',None,RunMode.CONFIRM,.5,.86,
        tmp_path/'tasks',tmp_path/'logs',tmp_path/'failures',[],automation_path=tmp_path/'automation.yaml',
        scenes_path=tmp_path/'scenes',interrupts_path=tmp_path/'interrupts')
    TaskDocumentService(config.tasks_path).create('demo','演示')
    screen=np.random.default_rng(42).integers(0,255,(1280,720,3),dtype=np.uint8)
    _,encoded=cv2.imencode('.png',screen)
    image='data:image/png;base64,'+base64.b64encode(encoded).decode()
    client=TestClient(create_app(config,token='secret'),headers={'X-Workbench-Token':'secret'})
    return client,image


@pytest.mark.parametrize('search_mode',['padding','manual','full-screen'])
def test_capture_preview_commit_and_local_recognize(tmp_path,search_mode,monkeypatch):
    monkeypatch.chdir(tmp_path)
    client,image=client_image(tmp_path)
    body={'task':'demo','image':image,'capture':{'template_id':'entry','template_rect':[10,20,40,60],
        'search_mode':search_mode,'padding':0,'search_rect':[0,0,100,100]}}
    preview=client.post('/api/v1/capture/task-template/preview',json=body)
    assert preview.status_code==200,preview.text
    assert not (tmp_path/'tasks/demo/states/entry.png').exists()
    result=client.post('/api/v1/capture/commit',json={'preview_token':preview.json()['preview_token']})
    assert result.status_code==200,result.text
    recognized=client.post('/api/v1/recognize',json={'task':'demo','image':image})
    assert recognized.status_code==200,recognized.text
    assert recognized.json()['matches']['entry'][0]['rectangle']==[10,20,40,60]


def test_capture_rejects_external_change(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    client,image=client_image(tmp_path)
    preview=client.post('/api/v1/capture/task-template/preview',json={'task':'demo','image':image,
        'capture':{'template_id':'entry','template_rect':[10,20,40,60]}}).json()
    path=tmp_path/'tasks/demo/task.yaml'
    path.write_text(path.read_text(encoding='utf-8')+'\n# external edit\n',encoding='utf-8')
    response=client.post('/api/v1/capture/commit',json={'preview_token':preview['preview_token']})
    assert response.status_code==409
    assert '# external edit' in path.read_text(encoding='utf-8')


def test_capture_match_preview_uses_in_memory_template_without_writing(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    client,image=client_image(tmp_path)
    result=client.post('/api/v1/capture/task-template/match',json={
        'template_image':image,'screen_image':image,'template_rect':[10,20,40,60],
        'search_mode':'full-screen','threshold':.97,
    })
    assert result.status_code==200,result.text
    data=result.json()
    assert data['matched'] and data['matches'][0]['rectangle']==[10,20,40,60]
    assert data['best_confidence']>=.99
    assert not (tmp_path/'tasks/demo/states').exists()


def test_ocr_test_defaults(tmp_path,monkeypatch):
    from shengshu_bot.ocr import RapidOcrService, OcrResult
    monkeypatch.setattr(RapidOcrService,'recognize',lambda *args:OcrResult('剩余次数：2/3',.99))
    client,image=client_image(tmp_path)
    result=client.post('/api/v1/capture/ocr-test',json={'image':image,'region':[0,0,100,50],
        'pattern':r'(?P<remain>\d+)/(?P<total>\d+)','defaults':{'remain':'0','total':'0'}})
    assert result.status_code==200,result.text
    assert result.json()['resolved_groups']=={'remain':'2','total':'3'}

def test_ocr_test_treats_blank_regex_as_unconfigured(tmp_path,monkeypatch):
    from shengshu_bot.ocr import RapidOcrService, OcrResult
    monkeypatch.setattr(RapidOcrService,'recognize',lambda *args:OcrResult('福利大厅',.99))
    client,image=client_image(tmp_path)
    result=client.post('/api/v1/capture/ocr-test',json={'image':image,'region':[0,0,100,50],
        'pattern':'   ','defaults':{'result':'0'}})
    assert result.status_code==200,result.text
    assert result.json()['regex_configured'] is False
    assert result.json()['matched'] is False
    assert result.json()['resolved_groups']=={'result':'0'}

def test_scene_anchor_and_route_template_capture(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path);client,image=client_image(tmp_path)
    assert client.post('/api/v1/scenes/scene.home/document',json={'name':'主页'}).status_code==200
    body={'scene':'scene.home','image':image,'capture':{'anchor_id':'home-title','scene_name':'主页','template_rect':[10,20,40,60],'search_mode':'padding','padding':0}}
    preview=client.post('/api/v1/capture/scene-anchor/preview',json=body)
    assert preview.status_code==200,preview.text
    response=client.post('/api/v1/capture/commit',json={'preview_token':preview.json()['preview_token']})
    assert response.status_code==200,response.text
    assert client.get('/api/v1/scenes/scene.home/properties').json()['raw']['anchors']==[]
    body['capture']={'template_id':'close','template_rect':[10,20,40,60],'search_mode':'padding','padding':0}
    preview=client.post('/api/v1/capture/scene-template/preview',json=body)
    assert preview.status_code==200,preview.text
    response=client.post('/api/v1/capture/commit',json={'preview_token':preview.json()['preview_token']})
    assert response.status_code==200,response.text

def test_ocr_recipe_saved_without_modifying_task(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path);client,image=client_image(tmp_path)
    path=tmp_path/'tasks/demo/task.yaml';before=path.read_bytes()
    body={'task':'demo','image':image,'capture':{'recipe_id':'remaining','region':[0,0,100,50],'pattern':r'(?P<remain>\d+)','defaults':{'remain':'0'}}}
    preview=client.post('/api/v1/capture/ocr-region/preview',json=body)
    assert preview.status_code==200,preview.text
    assert path.read_bytes()==before
    response=client.post('/api/v1/capture/commit',json={'preview_token':preview.json()['preview_token']})
    assert response.status_code==200,response.text
    assert path.read_bytes()==before and (tmp_path/'tasks/demo/ocr/remaining.yaml').exists()

def test_assets_return_ocr_recipe_and_delete_only_unreferenced_png(tmp_path):
    from test_asset_management import change
    client,image=client_image(tmp_path)
    root=tmp_path/"tasks/demo";(root/"ocr").mkdir();(root/"states").mkdir()
    (root/"states"/"unused.png").write_bytes(b"png")
    recipe={"id":"remaining","variables":{"remaining_raw":{"type":"string","default":""}},"workflows":{"main":{"steps":[
        {"id":"read","type":"ocr","region":{"x":1,"y":2,"width":3,"height":4},"output":"remaining_raw","confidence_output":"remaining_confidence","accepted_output":"remaining_accepted"},
        {"id":"extract","type":"regex","input":"remaining_raw","pattern":r"(?P<remain>\d+)","matched_output":"remaining_matched","groups":{}}]}}}
    (root/"ocr"/"remaining.yaml").write_text(yaml.safe_dump(recipe),encoding="utf-8")
    assets=client.get("/api/v1/tasks/demo/assets").json()
    assert assets["ocr_recipes"][0]["id"]=="remaining" and assets["ocr_recipes"][0]["regex"]["pattern"] and assets["ocr_recipes"][0]["file"]=="ocr/remaining.yaml"
    assert assets["ocr_recipes"][0]["regex"]["groups"]["remain"]["output"]=="remaining_remain_text"
    assert change(client,{"operation":"delete","file":"ocr/remaining.yaml"}).status_code==200
    assert not (root/"ocr"/"remaining.yaml").exists()
    assert change(client,{"operation":"delete","file":"states/unused.png"}).status_code==200
    assert not (root/"states"/"unused.png").exists()
    (root/"states"/"entry.png").write_bytes(b"png")
    doc=TaskDocumentService(tmp_path/"tasks").load("demo");raw=doc.raw;raw["templates"]={"entry":{"file":"states/entry.png","threshold":.86}};TaskDocumentService(tmp_path/"tasks").commit("demo",doc.revision,yaml.safe_dump(raw,sort_keys=False),{})
    deleted=change(client,{"operation":"delete","file":"states/entry.png"})
    assert deleted.status_code==200 and deleted.json()["items"]==[]
    assert not (root/"states"/"entry.png").exists() and "entry" not in TaskDocumentService(tmp_path/"tasks").load("demo").raw["templates"]
    (root/"states"/"entry.png").write_bytes(b"png")
    doc=TaskDocumentService(tmp_path/"tasks").load("demo");raw=doc.raw;raw["templates"]={"entry":{"file":"states/entry.png","threshold":.86}};raw["workflows"]["main"]["steps"]=[{"id":"tap","type":"click","target":{"template":"entry"}}];TaskDocumentService(tmp_path/"tasks").commit("demo",doc.revision,yaml.safe_dump(raw,sort_keys=False),{})
    blocked=change(client,{"operation":"delete","file":"states/entry.png"})
    assert blocked.status_code==422 and "tap" in str(blocked.json())
