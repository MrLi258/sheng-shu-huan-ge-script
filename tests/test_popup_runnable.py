import cv2
import numpy as np
import pytest
import yaml
from fastapi.testclient import TestClient

from shengshu_bot.config import AppConfig
from shengshu_bot.runtime import RunMode
from shengshu_bot.workbench.popup_documents import PopupDocumentService
from shengshu_bot.workbench.server import create_app


def config(tmp_path):
    return AppConfig('fake','unused',720,1280,'fake.game',None,RunMode.DRY_RUN,.1,.9,tmp_path/'tasks',tmp_path/'logs',tmp_path/'failures',[],automation_path=tmp_path/'automation.yaml',scenes_path=tmp_path/'scenes',interrupts_path=tmp_path/'interrupts')


def make_runnable(service, popup_id):
    root=service._root(popup_id);(root/'anchors').mkdir()
    cv2.imwrite(str(root/'anchors/entry.png'),np.zeros((20,20,3),np.uint8))
    current=service.properties(popup_id)
    raw={**current['raw'],'anchors':[{'file':'anchors/entry.png','threshold':.9}],'workflow':'main'}
    service.save_properties(popup_id,current['revision'],raw)


def test_popup_listing_reports_each_runnable_state_without_one_bad_document_poisoning_others(tmp_path):
    service=PopupDocumentService(tmp_path/'interrupts',tmp_path/'tasks')
    service.create('ready','可运行');service.create('draft','草稿');make_runnable(service,'ready')
    broken=tmp_path/'interrupts'/'broken';broken.mkdir()
    (broken/'interrupt.yaml').write_text('schema_version: 2\nid: wrong\n',encoding='utf-8')

    items={item['id']:item for item in service.list_popups()}
    assert items['ready']['runnable'] is True and items['ready']['reason'] is None
    assert items['draft']['runnable'] is False and '锚点' in items['draft']['reason']
    assert items['broken']['runnable'] is False and items['broken']['reason']

    current=service.properties('ready');current['raw']['poll_interval_seconds']=3601
    with pytest.raises(ValueError,match='poll_interval_seconds'):
        service.preview_properties('ready',current['revision'],current['raw'])


def test_referenced_popup_cannot_be_changed_back_to_draft(tmp_path):
    cfg=config(tmp_path);service=PopupDocumentService(cfg.interrupts_path,cfg.tasks_path)
    service.create('notice','提示');make_runnable(service,'notice')
    cfg.automation_path.write_text(yaml.safe_dump({'schema_version':2,'profiles':{'default':{'enabled_interrupts':['notice'],'routine':[],'scheduled':[]}}}),encoding='utf-8')

    with TestClient(create_app(cfg,token='test')) as client:
        client.headers['X-Workbench-Token']='test'
        item=client.get('/api/v1/popups').json()[0]
        assert item['runnable'] is True and item['reason'] is None
        props=client.get('/api/v1/popups/notice/properties').json()
        props['raw']['workflow']=None
        response=client.post('/api/v1/popups/notice/properties/preview',json={'source_revision':props['revision'],'raw':props['raw']})
        assert response.status_code==422 and '执行方案引用' in response.json()['message']
