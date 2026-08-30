import base64
import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from shengshu_bot.config import AppConfig
from shengshu_bot.runtime import RunMode
from shengshu_bot.workbench.server import create_app
from shengshu_bot.workbench.documents import TaskDocumentService


def client_image(tmp_path):
    config=AppConfig('fake','adb',720,1280,'game',None,RunMode.CONFIRM,.5,.86,
        tmp_path/'tasks',tmp_path/'logs',tmp_path/'failures',[],scenes_path=tmp_path/'scenes')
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


def test_ocr_test_defaults(tmp_path,monkeypatch):
    from shengshu_bot.ocr import RapidOcrService, OcrResult
    monkeypatch.setattr(RapidOcrService,'recognize',lambda *args:OcrResult('剩余次数：2/3',.99))
    client,image=client_image(tmp_path)
    result=client.post('/api/v1/capture/ocr-test',json={'image':image,'region':[0,0,100,50],
        'pattern':r'(?P<remain>\d+)/(?P<total>\d+)','defaults':{'remain':'0','total':'0'}})
    assert result.status_code==200,result.text
    assert result.json()['resolved_groups']=={'remain':'2','total':'3'}

def test_scene_anchor_and_route_template_capture(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path);client,image=client_image(tmp_path)
    body={'scene':'scene.home','image':image,'capture':{'anchor_id':'home-title','scene_name':'主页','template_rect':[10,20,40,60],'search_mode':'padding','padding':0}}
    preview=client.post('/api/v1/capture/scene-anchor/preview',json=body)
    assert preview.status_code==200,preview.text
    response=client.post('/api/v1/capture/commit',json={'preview_token':preview.json()['preview_token']})
    assert response.status_code==200,response.text
    from shengshu_bot.scenes import SceneLoader
    assert 'scene.home' in SceneLoader().load(tmp_path/'scenes').scenes
    body['capture']={'template_id':'close','template_rect':[10,20,40,60],'search_mode':'padding','padding':0}
    preview=client.post('/api/v1/capture/scene-template/preview',json=body)
    assert preview.status_code==200,preview.text
    response=client.post('/api/v1/capture/commit',json={'preview_token':preview.json()['preview_token']})
    assert response.status_code==200,response.text

def test_ocr_recipe_merges_task_only_after_commit(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path);client,image=client_image(tmp_path)
    path=tmp_path/'tasks/demo/task.yaml';before=path.read_bytes()
    body={'task':'demo','image':image,'capture':{'recipe_id':'remaining','region':[0,0,100,50],'pattern':r'(?P<remain>\d+)','defaults':{'remain':'0'}}}
    preview=client.post('/api/v1/capture/ocr-region/preview',json=body)
    assert preview.status_code==200,preview.text
    assert path.read_bytes()==before
    response=client.post('/api/v1/capture/commit',json={'preview_token':preview.json()['preview_token']})
    assert response.status_code==200,response.text
    assert path.read_bytes()!=before and (tmp_path/'tasks/demo/ocr/remaining.yaml').exists()
