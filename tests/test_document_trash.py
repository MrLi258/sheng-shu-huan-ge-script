import yaml
from fastapi.testclient import TestClient

from shengshu_bot.config import AppConfig
from shengshu_bot.runtime import RunMode
from shengshu_bot.workbench.documents import TaskDocumentService
from shengshu_bot.workbench.server import create_app


def client(tmp_path):
    config=AppConfig('fake','adb',720,1280,'game',None,RunMode.DRY_RUN,.1,.97,
        tmp_path/'tasks',tmp_path/'logs',tmp_path/'failures',[],automation_path=tmp_path/'automation.yaml',
        scenes_path=tmp_path/'scenes',interrupts_path=tmp_path/'interrupts')
    return TestClient(create_app(config,token='test'),headers={'X-Workbench-Token':'test'}),config


def commit(client,preview):
    return client.post('/api/v1/documents/operations/commit',json={'confirmed':True,'preview_token':preview['preview_token']})


def test_delete_restore_and_purge_all_document_kinds(tmp_path):
    api,config=client(tmp_path);TaskDocumentService(config.tasks_path).create('old-task','旧任务')
    assert api.post('/api/v1/popups/old-popup/document',json={'name':'旧弹窗'}).status_code==200
    assert api.post('/api/v1/scenes/scene.home/document',json={'name':'主页'}).status_code==200
    assert api.post('/api/v1/scenes/scene.home.child/document',json={'name':'子场景'}).status_code==200
    request={'operation':'delete','documents':[{'kind':'task','id':'old-task'},{'kind':'popup','id':'old-popup'},{'kind':'scene','id':'scene.home.child'}]}
    preview=api.post('/api/v1/documents/operations/preview',json=request).json()
    assert preview['can_commit'] and commit(api,preview).status_code==200
    assert not (config.tasks_path/'old-task').exists() and not (config.interrupts_path/'old-popup').exists()
    trash=api.get('/api/v1/documents/trash').json();assert len(trash)==3
    restore=api.post('/api/v1/documents/operations/preview',json={'operation':'restore','trash_ids':[x['trash_id'] for x in trash]}).json()
    assert restore['can_commit'] and commit(api,restore).status_code==200
    assert (config.tasks_path/'old-task/task.yaml').is_file() and (config.interrupts_path/'old-popup/interrupt.yaml').is_file()
    preview=api.post('/api/v1/documents/operations/preview',json=request).json();assert commit(api,preview).status_code==200
    trash=api.get('/api/v1/documents/trash').json()
    purge=api.post('/api/v1/documents/operations/preview',json={'operation':'purge','trash_ids':[x['trash_id'] for x in trash]}).json()
    assert purge['can_commit'] and commit(api,purge).status_code==200 and api.get('/api/v1/documents/trash').json()==[]


def test_references_home_and_stale_preview_block_deletion(tmp_path):
    api,config=client(tmp_path);service=TaskDocumentService(config.tasks_path);service.create('used','被引用');caller=service.create('caller','调用方')
    caller.raw['workflows']['main']['steps']=[{'id':'call','type':'call-workflow','task':'used','workflow':'main'}]
    service.commit('caller',caller.revision,yaml.safe_dump(caller.raw,allow_unicode=True),{})
    blocked=api.post('/api/v1/documents/operations/preview',json={'operation':'delete','documents':[{'kind':'task','id':'used'}]}).json()
    assert not blocked['can_commit'] and blocked['blockers'][0]['kind']=='call-workflow'
    grouped=api.post('/api/v1/documents/operations/preview',json={'operation':'delete','documents':[{'kind':'task','id':'used'},{'kind':'task','id':'caller'}]}).json()
    assert grouped['can_commit']
    (config.tasks_path/'used/extra.txt').write_text('changed',encoding='utf-8')
    assert commit(api,grouped).status_code==409
    assert api.post('/api/v1/scenes/scene.home/document',json={'name':'主页'}).status_code==200
    home=api.post('/api/v1/documents/operations/preview',json={'operation':'delete','documents':[{'kind':'scene','id':'scene.home'}]}).json()
    assert not home['can_commit'] and any(x['kind']=='protected' for x in home['blockers'])


def test_invalid_popup_can_be_recycled_without_loading(tmp_path):
    api,config=client(tmp_path);root=config.interrupts_path/'broken';root.mkdir(parents=True);(root/'interrupt.yaml').write_text('id: broken\nname: one\nname: two\n',encoding='utf-8')
    preview=api.post('/api/v1/documents/operations/preview',json={'operation':'delete','documents':[{'kind':'popup','id':'broken'}]}).json()
    assert preview['can_commit'] and commit(api,preview).status_code==200 and not root.exists()


def test_batch_move_failure_rolls_back_every_document(tmp_path,monkeypatch):
    api,config=client(tmp_path);service=TaskDocumentService(config.tasks_path);service.create('one','一');service.create('two','二')
    preview=api.post('/api/v1/documents/operations/preview',json={'operation':'delete','documents':[{'kind':'task','id':'one'},{'kind':'task','id':'two'}]}).json()
    original=__import__('shengshu_bot.workbench.document_trash',fromlist=['os']).os.replace;calls=0
    def fail_second(source,target):
        nonlocal calls
        if str(target).endswith('document'):
            calls+=1
            if calls==2:raise OSError('simulated move failure')
        return original(source,target)
    monkeypatch.setattr('shengshu_bot.workbench.document_trash.os.replace',fail_second)
    try:response=commit(api,preview)
    except OSError:pass
    else:assert response.status_code>=500
    assert (config.tasks_path/'one/task.yaml').is_file() and (config.tasks_path/'two/task.yaml').is_file()
    assert api.get('/api/v1/documents/trash').json()==[]
