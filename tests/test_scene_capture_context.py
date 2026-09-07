"""Use the production context factory: a bare TaskContext hides Scene coupling."""
import time
from unittest.mock import Mock

import numpy as np
import pytest
from fastapi.testclient import TestClient

from shengshu_bot.cli import _context
from shengshu_bot.config import AppConfig
from shengshu_bot.device import FakeDevice
from shengshu_bot.runtime import RunMode
from shengshu_bot.scenes import SceneLoader, SceneRecognizer, SceneError
from shengshu_bot.vision import VisionEngine
from shengshu_bot.workbench.documents import TaskDocumentService
from shengshu_bot.workbench.scene_documents import SceneDocumentService
from shengshu_bot.workbench.server import create_app


@pytest.mark.parametrize('broken',['empty-anchor','malformed-scene'])
def test_device_features_and_independent_debug_do_not_load_scenes(tmp_path,broken,monkeypatch):
    config=AppConfig('fake','unused',720,1280,'fake',None,RunMode.DRY_RUN,.01,.86,
        tmp_path/'tasks',tmp_path/'logs',tmp_path/'failures',[],automation_path=tmp_path/'automation.yaml',scenes_path=tmp_path/'scenes',interrupts_path=tmp_path/'interrupts')
    scenes=SceneDocumentService(config.scenes_path,config.tasks_path)
    scenes.create('scene.home','草稿主页')
    tasks=TaskDocumentService(config.tasks_path)
    tasks.create('demo','独立调试')
    if broken=='malformed-scene':
        bad=config.scenes_path/'bad';bad.mkdir()
        (bad/'scene.yaml').write_text('invalid: [',encoding='utf-8')
    frame=np.random.default_rng(2).integers(0,255,(1280,720,3),dtype=np.uint8)
    device=FakeDevice([frame]);device.screenshot=Mock(wraps=device.screenshot)
    device.serial='fake';device.is_online=Mock(return_value=True);device.display_size=Mock(return_value=(720,1280))
    factory=Mock(side_effect=lambda mode=RunMode.DRY_RUN:_context(config,device,mode))
    monkeypatch.setattr('shengshu_bot.cli.shutil.which',lambda _: 'fake-adb')
    with TestClient(create_app(config,token='test',context_factory=factory,device=device),headers={'X-Workbench-Token':'test'}) as client:
        assert client.get('/api/v1/bootstrap').status_code==200
        catalog=client.get('/api/v1/documents')
        assert catalog.status_code==200,catalog.text
        assert any(item['id']=='demo' for item in catalog.json())
        if broken=='malformed-scene':assert next(item for item in catalog.json() if item['id']=='scene.bad')['error']
        shot=client.post('/api/v1/capture/screenshot',json={})
        assert shot.status_code==200,shot.text
        assert device.screenshot.call_count==1 and factory.call_count==0
        check=client.post('/api/v1/environment/check',json={})
        assert check.status_code==200
        assert device.is_online.called and factory.call_count==0
        if broken=='empty-anchor':
            assert '[FAIL] Scenes' in check.json()['checks']
            preview=client.post('/api/v1/capture/scene-anchor/preview',json={'kind':'scene','scene':'scene.home','image':shot.json()['image'],'capture':{'anchor_id':'first','template_rect':[100,100,180,140]}})
            assert preview.status_code==200,preview.text
            saved=client.post('/api/v1/capture/commit',json={'preview_token':preview.json()['preview_token']})
            assert saved.status_code==200,saved.text
            assert scenes.properties('scene.home')['raw']['anchors']==[]
            assert client.post('/api/v1/recognize',json={'task':'demo'}).status_code==200
            assert factory.call_count==0
            assert client.post('/api/v1/recognize/scenes',json={'image':shot.json()['image']}).status_code==400
        run=client.post('/api/v1/runs',json={'task':'demo','mode':'dry-run','as_workflow':True})
        assert run.status_code==200,run.text
        for _ in range(100):
            state=client.get('/api/v1/runs/'+run.json()['id']).json()
            if state['status'] in ('success','failed'):break
            time.sleep(.01)
        assert state['status']=='success',state
        assert factory.call_count==1
    assert device.actions==[]


def test_empty_anchor_catalog_cannot_enter_recognition(tmp_path):
    scenes=SceneDocumentService(tmp_path/'scenes',tmp_path/'tasks')
    scenes.create('scene.home','草稿')
    recognizer=SceneRecognizer(VisionEngine(),SceneLoader().load(tmp_path/'scenes',allow_drafts=True))
    with pytest.raises(SceneError,match='草稿缺少识别锚点'):
        recognizer.recognize(np.zeros((1280,720,3),dtype=np.uint8))
