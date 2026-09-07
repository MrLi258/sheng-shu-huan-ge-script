from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from shengshu_bot.yaml_validation import strict_load, DuplicateKeyError
from shengshu_bot.workbench.documents import TaskDocumentService, preserve_comments
from shengshu_bot.workflow import TaskDefinitionLoader
from shengshu_bot.workbench.server import create_app
from shengshu_bot.config import AppConfig
from shengshu_bot.runtime import RunMode

@pytest.mark.parametrize('text', ['a: 1\na: 1\n','templates:\n  same: {}\n  same: {}\n','steps:\n- id: first\n  id: second\n'])
def test_reject_duplicates_at_every_depth(text):
    with pytest.raises(DuplicateKeyError,match='首次位于第 .*再次位于第'):
        strict_load(text)

def test_comments_distinct_scopes_and_merge_defaults():
    assert strict_load('# a: 0\na: 1\nb: {a: 2}') == {'a':1,'b':{'a':2}}
    assert strict_load('defaults: &d {a: 1}\nvalue: {<<: *d, a: 2}')['value']=={'a':2}

def test_preview_rejects_duplicate_before_comment_merge():
    with pytest.raises(DuplicateKeyError):preserve_comments('a: 0\n','a: 1\na: 2\n')

def test_task_api_rejects_load_preview_and_save_without_writes(tmp_path):
    service=TaskDocumentService(tmp_path/'tasks');doc=service.create('demo','测试')
    config=AppConfig('fake','adb',720,1280,'game',None,RunMode.CONFIRM,.5,.86,tmp_path/'tasks',tmp_path/'logs',tmp_path/'failures',[],automation_path=tmp_path/'automation.yaml',scenes_path=tmp_path/'scenes',interrupts_path=tmp_path/'interrupts')
    headers={'X-Workbench-Token':'secret'}
    with TestClient(create_app(config,token='secret')) as client:
        invalid=doc.yaml_text+'name: 重复名称\n'
        result=client.post('/api/v1/tasks/demo/preview',headers=headers,json={'source_revision':doc.revision,'yaml_text':invalid})
        assert result.status_code in (400,422)
        assert '重复键' in result.json()['message']
        assert service.load('demo').yaml_text==doc.yaml_text
        with pytest.raises(DuplicateKeyError):service.commit('demo',doc.revision,invalid,{})
        path=tmp_path/'tasks/demo/task.yaml';path.write_text(invalid,encoding='utf-8')
        with pytest.raises(ValueError,match='重复键'):TaskDefinitionLoader().load(path.parent)
        listing=client.get('/api/v1/tasks',headers=headers).json()
        assert listing[0]['invalid'] and '重复键' in listing[0]['error']
        result=client.get('/api/v1/tasks/demo',headers=headers)
        assert result.status_code in (400,422) and '重复键' in result.json()['message']
        assert path.read_text(encoding='utf-8')==invalid
