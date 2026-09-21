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
        assert client.post('/api/v1/popups/popup/document',json={'name':'测试弹窗'}).status_code==200
        popup_catalog=client.get('/api/v1/catalog/workflows').json()
        assert any(item.get('document_kind')=='popup' and item.get('task')=='popup' and item.get('workflow')=='main' for item in popup_catalog)
        active=client.get('/api/v1/automation').json();active['raw']['profiles']['default']['enabled_interrupts']=['popup']
        rejected=client.post('/api/v1/automation/preview',json={'source_revision':active['revision'],'yaml_text':yaml.safe_dump(active['raw'])})
        assert rejected.status_code==422 and '不可运行弹窗 popup' in rejected.json()['message']
        _,png=cv2.imencode('.png',np.zeros((1280,720,3),np.uint8))
        image='data:image/png;base64,'+base64.b64encode(png).decode()
        capture={'anchor_id':'entry','template_rect':[0,0,30,20],'threshold':.9,'search_mode':'full-screen'}
        proposal=client.post('/api/v1/capture/popup-anchor/preview',json={'kind':'popup','popup':'popup','image':image,'capture':capture});assert proposal.status_code==200,proposal.text
        assert client.post('/api/v1/capture/commit',json={'preview_token':proposal.json()['preview_token']}).status_code==200
        anchor=next(item for item in client.get('/api/v1/popups/popup/assets').json()['items'] if item['file']=='anchors/entry.png')
        assert anchor['kind']=='popup-anchor' and anchor['metadata']['threshold']==.9
        template={**capture,'template_id':'open-rp','relative_directory':'actions'}
        proposal=client.post('/api/v1/capture/popup-template/preview',json={'kind':'popup','popup':'popup','image':image,'capture':template});assert proposal.status_code==200,proposal.text
        assert client.post('/api/v1/capture/commit',json={'preview_token':proposal.json()['preview_token']}).status_code==200
        popup=client.get('/api/v1/popups/popup/properties').json();popup['raw'].update(workflow='main',anchors=[{'file':'anchors/entry.png','threshold':.9}])
        body={'source_revision':popup['revision'],'raw':popup['raw']};proposal=client.post('/api/v1/popups/popup/properties/preview',json=body);assert proposal.status_code==200,proposal.text
        assert client.put('/api/v1/popups/popup/properties',json={**body,'preview_token':proposal.json()['preview_token'],'confirmed':True}).status_code==200
        saved=client.get('/api/v1/popups/popup/properties').json();saved['raw']['anchors'][0]['file']='../../outside.png'
        assert client.post('/api/v1/popups/popup/properties/preview',json={'source_revision':saved['revision'],'raw':saved['raw']}).status_code==422
        assert client.get('/api/v1/catalog/workflows').json()[0]['task']=='demo'

def test_schedule_times_remain_strings_after_comment_preserving_preview(tmp_path):
    config=AppConfig('fake','unused',720,1280,'fake.game',None,RunMode.DRY_RUN,.1,.9,tmp_path/'tasks',tmp_path/'logs',tmp_path/'failures',[],automation_path=tmp_path/'automation.yaml',scenes_path=tmp_path/'scenes',interrupts_path=tmp_path/'interrupts')
    TaskDocumentService(config.tasks_path).create('timed','定时任务')
    config.automation_path.write_text('schema_version: 2\nprofiles:\n  default:\n    mode: continuous\n    routine: []\n',encoding='utf-8')
    with TestClient(create_app(config,token='test')) as client:
        client.headers['X-Workbench-Token']='test'
        doc=client.get('/api/v1/automation').json()
        doc['raw']['profiles']['default']['scheduled']=[{'id':'timed','task':'timed','priority':300,'windows':[{'start':'11:00','end':'11:20'}]}]
        preview=client.post('/api/v1/automation/preview',json={'source_revision':doc['revision'],'yaml_text':yaml.safe_dump(doc['raw'],allow_unicode=True)})
        assert preview.status_code==200,preview.text
        assert preview.json()['raw']['profiles']['default']['scheduled'][0]['windows'][0]=={'start':'11:00','end':'11:20'}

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
    saved=yaml.safe_dump({'schema_version':2,'profiles':{'default':{'mode':'once','routine':[{'task':'demo','inputs':{'potion':2}}]}}})
    plan.write_text(saved,encoding='utf-8')
    config=AppConfig('fake','unused',720,1280,'fake.game',None,RunMode.DRY_RUN,.1,.9,tmp_path/'tasks',tmp_path/'logs',tmp_path/'failures',[],automation_path=plan,scenes_path=tmp_path/'scenes',interrupts_path=tmp_path/'interrupts')
    context=TaskContext(FakeDevice([image]),VisionEngine(),RunMode.DRY_RUN,720,1280,.01,[],tmp_path/'failures')
    manager=DaemonManager(config,lambda mode:context)
    manager.start('default',RunMode.DRY_RUN,{'demo':{'potion':3}})
    manager._thread.join(5)
    assert not manager._thread.is_alive() and manager.error is None
    assert context.variables.get('level')==3
    assert task.variables['level'].default==0 and plan.read_text(encoding='utf-8')==saved

def test_daemon_static_state_completes_and_is_exposed_in_snapshot(tmp_path):
    import time
    from shengshu_bot.workbench.daemon import DaemonManager
    from shengshu_bot.runtime import TaskContext
    from shengshu_bot.device import FakeDevice
    from shengshu_bot.vision import VisionEngine
    from test_workflow_reuse import write_task
    write_task(tmp_path/'tasks','counter',[{'id':'increment','type':'set','variable':'count','value':'count + 1'}],variables={'count':{'type':'integer','default':0,'static':True}})
    scene=tmp_path/'scenes'/'home';scene.mkdir(parents=True)
    image=np.random.default_rng(124).integers(0,255,(1280,720,3),np.uint8);cv2.imwrite(str(scene/'anchor.png'),image[20:50,20:50])
    (scene/'scene.yaml').write_text(yaml.safe_dump({'schema_version':2,'id':'scene.home','name':'主页','anchors':[{'file':'anchor.png','threshold':.99}]}),encoding='utf-8')
    plan=tmp_path/'automation.yaml';plan.write_text(yaml.safe_dump({'schema_version':2,'profiles':{'default':{'name':'日常','mode':'continuous','default_retry_seconds':.01,'routine':[{'task':'counter','complete_when':'count >= 2'}],'round_sequence':[{'tasks':['counter'],'repeat':1}]}}}),encoding='utf-8')
    config=AppConfig('fake','unused',720,1280,'fake.game',None,RunMode.DRY_RUN,.1,.9,tmp_path/'tasks',tmp_path/'logs',tmp_path/'failures',[],automation_path=plan,scenes_path=tmp_path/'scenes',interrupts_path=tmp_path/'interrupts')
    manager=DaemonManager(config,lambda mode:TaskContext(FakeDevice([image]),VisionEngine(),mode,720,1280,.01,[],tmp_path/'failures'))
    manager.start('default',RunMode.DRY_RUN)
    for _ in range(200):
        snapshot=manager.snapshot()
        tasks=(snapshot.get('state') or {}).get('tasks') or []
        if tasks and tasks[0]['status']=='completed':break
        time.sleep(.01)
    manager.stop();snapshot=manager.snapshot();variable=snapshot['state']['variables'][0]
    assert snapshot['run_id'] and snapshot['started_at'] and snapshot['profile_name']=='日常'
    assert variable['task_id']=='counter' and variable['value']==2 and variable['initialized']
    task_state=snapshot['state']['tasks'][0]
    assert task_state['task_name']=='counter' and task_state['silent'] and task_state['completion_reason']=='complete_when 已满足'
    assert task_state['condition_state']=='met' and task_state['condition_checked_at'] and task_state['completion_source']=='condition'

def test_paused_run_resumes_its_startup_snapshot(tmp_path):
    from shengshu_bot.workbench.daemon import DaemonManager
    from shengshu_bot.runtime import TaskContext
    from shengshu_bot.device import FakeDevice
    from shengshu_bot.vision import VisionEngine
    from test_workflow_reuse import write_task
    task=write_task(tmp_path/'tasks','slow',[{'id':'wait','type':'sleep','seconds':5}])
    scene=tmp_path/'scenes'/'home';scene.mkdir(parents=True)
    image=np.random.default_rng(125).integers(0,255,(1280,720,3),np.uint8);cv2.imwrite(str(scene/'anchor.png'),image[20:50,20:50])
    (scene/'scene.yaml').write_text(yaml.safe_dump({'schema_version':2,'id':'scene.home','name':'主页','anchors':[{'file':'anchor.png','threshold':.99}]}),encoding='utf-8')
    plan=tmp_path/'automation.yaml';plan.write_text(yaml.safe_dump({'schema_version':2,'profiles':{'default':{'mode':'continuous','routine':[{'task':'slow'}],'round_sequence':[{'tasks':['slow'],'repeat':1}]}}}),encoding='utf-8')
    config=AppConfig('fake','unused',720,1280,'fake.game',None,RunMode.DRY_RUN,.1,.9,tmp_path/'tasks',tmp_path/'logs',tmp_path/'failures',[],automation_path=plan,scenes_path=tmp_path/'scenes',interrupts_path=tmp_path/'interrupts')
    manager=DaemonManager(config,lambda mode:TaskContext(FakeDevice([image]),VisionEngine(),mode,720,1280,.01,[],tmp_path/'failures'))
    manager.start('default',RunMode.DRY_RUN);manager.pause();run_id=manager.run_id
    plan.write_text('schema_version: 1\n',encoding='utf-8');(task.root/'task.yaml').write_text('broken: true\n',encoding='utf-8')
    manager.start('default',RunMode.DRY_RUN);manager.pause()
    assert manager.run_id==run_id and manager.status=='paused' and manager.error is None
    manager.stop()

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
    config.automation_path.write_text(yaml.safe_dump({'schema_version':2,'profiles':{'default':{'routine':[{'task':'shared','enabled':False,'inputs':{'potion':2}}]}}}),encoding='utf-8')
    broken={**doc.raw,'user_parameters':{}}
    with pytest.raises(ValueError,match='执行方案'):service.preview('shared',doc.revision,yaml.safe_dump(broken))
