import base64
import numpy as np
import cv2
import yaml
from fastapi.testclient import TestClient
from shengshu_bot.config import AppConfig
from shengshu_bot.runtime import RunMode
from shengshu_bot.workbench.server import create_app
from shengshu_bot.workbench.documents import TaskDocumentService

def test_plan_and_popup_documents_validate_versions_paths_and_images(tmp_path):
    config=AppConfig('fake','unused',720,1280,'fake.game',None,RunMode.DRY_RUN,.1,.9,tmp_path/'tasks',tmp_path/'logs',tmp_path/'failures',[],automation_path=tmp_path/'automation.yaml',scenes_path=tmp_path/'scenes',interrupts_path=tmp_path/'interrupts')
    TaskDocumentService(config.tasks_path).create('demo','演示')
    with TestClient(create_app(config,token='test')) as client:
        client.headers['X-Workbench-Token']='test'
        doc=client.get('/api/v1/automation').json()
        assert doc['raw']['profiles']['default']['mode']=='once'
        doc['raw']['profiles']['default']['routine']=[{'task':'demo','enabled':True,'inputs':{}}]
        body={'source_revision':doc['revision'],'yaml_text':yaml.safe_dump(doc['raw'])}
        preview=client.post('/api/v1/automation/preview',json=body);assert preview.status_code==200,preview.text
        proposal=preview.json()
        save={**body,'yaml_text':proposal['yaml_text'],'preview_token':proposal['preview_token'],'confirmed':True}
        assert client.put('/api/v1/automation',json=save).status_code==200
        assert client.put('/api/v1/automation',json=save).status_code==409
        assert client.post('/api/v1/automation/preview',json=body).status_code==409
        popup=client.get('/api/v1/interrupts/popup').json()
        assert client.post('/api/v1/interrupts/popup/asset',json={'image':'invalid'}).status_code==422
        _,png=cv2.imencode('.png',np.zeros((20,30,3),np.uint8))
        asset=client.post('/api/v1/interrupts/popup/asset',json={'image':base64.b64encode(png).decode()}).json()
        popup['raw'].update(task='demo',workflow='main');popup['raw']['detection']['file']=asset['file']
        body={'source_revision':popup['revision'],'yaml_text':yaml.safe_dump(popup['raw'])}
        proposal=client.post('/api/v1/interrupts/popup/preview',json=body);assert proposal.status_code==200,proposal.text
        proposal=proposal.json()
        assert client.put('/api/v1/interrupts/popup',json={**body,'yaml_text':proposal['yaml_text'],'preview_token':proposal['preview_token'],'confirmed':True}).status_code==200
        saved=client.get('/api/v1/interrupts/popup').json();saved['raw']['detection']['file']='../../outside.png'
        assert client.post('/api/v1/interrupts/popup/preview',json={'source_revision':saved['revision'],'yaml_text':yaml.safe_dump(saved['raw'])}).status_code==422
        assert client.get('/api/v1/catalog/workflows').json()[0]['task']=='demo'

def test_daemon_temporary_parameters_override_plan_without_changing_documents(tmp_path):
    from shengshu_bot.workbench.daemon import DaemonManager
    from shengshu_bot.runtime import TaskContext
    from shengshu_bot.device import FakeDevice
    from shengshu_bot.vision import VisionEngine
    from test_workflow_reuse import write_task
    task=write_task(tmp_path/'tasks','demo',[{'id':'check','type':'assert','condition':'level == 3'}],variables={'level':{'type':'integer','default':0}},user_parameters={'potion':{'variable':'level','default':1,'choices':[1,2,3]}})
    scene=tmp_path/'scenes'/'home';scene.mkdir(parents=True)
    image=np.random.default_rng(123).integers(0,255,(1280,720,3),np.uint8)
    cv2.imwrite(str(scene/'anchor.png'),image[20:50,20:50])
    (scene/'scene.yaml').write_text(yaml.safe_dump({'schema_version':2,'id':'scene.home','name':'主页','anchors':[{'file':'anchor.png','threshold':.99}]}),encoding='utf-8')
    plan=tmp_path/'automation.yaml'
    saved=yaml.safe_dump({'schema_version':1,'profiles':{'default':{'mode':'once','routine':[{'task':'demo','inputs':{'potion':2}}]}}})
    plan.write_text(saved,encoding='utf-8')
    config=AppConfig('fake','unused',720,1280,'fake.game',None,RunMode.DRY_RUN,.1,.9,tmp_path/'tasks',tmp_path/'logs',tmp_path/'failures',[],automation_path=plan,scenes_path=tmp_path/'scenes',interrupts_path=tmp_path/'interrupts')
    context=TaskContext(FakeDevice([image]),VisionEngine(),RunMode.DRY_RUN,720,1280,.01,[],tmp_path/'failures')
    manager=DaemonManager(config,lambda mode:context)
    manager.start('default',RunMode.DRY_RUN,{'demo':{'potion':3}})
    manager._thread.join(5)
    assert not manager._thread.is_alive() and manager.error is None
    assert context.variables.get('level')==3
    assert task.variables['level'].default==0 and plan.read_text(encoding='utf-8')==saved

def test_saved_scene_popup_and_plan_references_block_broken_task_save(tmp_path):
    import pytest
    from types import SimpleNamespace
    from test_workflow_reuse import write_task
    config=SimpleNamespace(scenes_path=tmp_path/'scenes',interrupts_path=tmp_path/'interrupts',automation_path=tmp_path/'automation.yaml')
    task=write_task(tmp_path/'tasks','shared',[],variables={'level':{'type':'integer','default':0}},user_parameters={'potion':{'variable':'level','default':1}},workflows={'main':{'steps':[]},'part':{'interface':{},'steps':[]}})
    service=TaskDocumentService(tmp_path/'tasks',config);doc=service.load('shared')
    scene=config.scenes_path/'home';scene.mkdir(parents=True)
    route={**doc.raw,'id':'scene-routes','workflows':{'main':{'steps':[{'id':'shared-call','type':'call-workflow','task':'shared','workflow':'part'}]}}}
    (scene/'workflows.yaml').write_text(yaml.safe_dump(route),encoding='utf-8')
    broken={**doc.raw,'workflows':{'main':{'steps':[]}}}
    with pytest.raises(ValueError,match='Scene'):service.preview('shared',doc.revision,yaml.safe_dump(broken))
    (scene/'workflows.yaml').unlink()
    popup=config.interrupts_path/'popup';popup.mkdir(parents=True)
    (popup/'interrupt.yaml').write_text(yaml.safe_dump({'id':'popup','task':'shared','workflow':'part'}),encoding='utf-8')
    with pytest.raises(ValueError,match='弹窗'):service.preview('shared',doc.revision,yaml.safe_dump(broken))
    (popup/'interrupt.yaml').unlink()
    config.automation_path.write_text(yaml.safe_dump({'schema_version':1,'profiles':{'default':{'routine':[{'task':'shared','inputs':{'potion':2}}]}}}),encoding='utf-8')
    broken={**doc.raw,'user_parameters':{}}
    with pytest.raises(ValueError,match='执行方案'):service.preview('shared',doc.revision,yaml.safe_dump(broken))
