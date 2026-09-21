import json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from shengshu_bot.config import AppConfig
from shengshu_bot.runtime import RunMode
from shengshu_bot.workbench.documents import TaskDocumentService,preserve_comments
from shengshu_bot.workbench.server import create_app
from shengshu_bot.workflow.expressions import ExpressionEvaluator,ExpressionError

@pytest.fixture
def client(tmp_path):
    TaskDocumentService(tmp_path/"tasks").create("demo","演示")
    config=AppConfig("fake","adb",720,1280,"game",None,RunMode.CONFIRM,.5,.86,tmp_path/"tasks",tmp_path/"logs",tmp_path/"failures",[],automation_path=tmp_path/"automation.yaml",scenes_path=tmp_path/"scenes",interrupts_path=tmp_path/"interrupts")
    with TestClient(create_app(config,token="secret"),headers={"X-Workbench-Token":"secret"}) as client:yield client

def test_save_requires_matching_one_time_preview(client):
    doc=client.get("/api/v1/tasks/demo").json()
    body={"source_revision":doc["revision"],"yaml_text":doc["yaml_text"],"layout":{}}
    assert client.put("/api/v1/tasks/demo",json={**body,"confirmed":True}).status_code==409
    preview=client.post("/api/v1/tasks/demo/preview",json=body).json()
    good={**body,"yaml_text":preview["yaml_text"],"confirmed":True,"preview_token":preview["preview_token"]}
    assert client.put("/api/v1/tasks/demo",json=good).status_code==200
    assert client.put("/api/v1/tasks/demo",json=good).status_code==409


def test_clipboard_routes_are_read_only_and_use_unsaved_draft(client):
    doc=client.get('/api/v1/tasks/demo').json()
    raw=doc['raw'];raw['workflows']['main']['steps']=[{'id':'draft','type':'noop'}]
    exported=client.post('/api/v1/tasks/demo/clipboard/export',json={'raw':raw,'layout':{},'workflow':'main','ids':['draft']})
    assert exported.status_code==200,exported.text
    result=client.post('/api/v1/tasks/demo/clipboard/preview',json={'raw':raw,'layout':{},'workflow':'main','scope':[],'index':1,'fragment':exported.json()})
    assert result.status_code==200,result.text
    assert result.json()['issues']==[]
    assert result.json()['insertedIds']==['draft-copy']
    assert client.get('/api/v1/tasks/demo').json()['raw']['workflows']['main']['steps']==[]

def test_preview_rejects_changed_content(client):
    doc=client.get("/api/v1/tasks/demo").json()
    body={"source_revision":doc["revision"],"yaml_text":doc["yaml_text"],"layout":{}}
    preview=client.post("/api/v1/tasks/demo/preview",json=body).json()
    assert client.put("/api/v1/tasks/demo",json={**body,"confirmed":True,"preview_token":preview["preview_token"],"layout":{"nodes":{"x":{"x":1}}}}).status_code==409

def test_http_errors_have_actionable_message(client):
    response=client.put("/api/v1/tasks/demo",json={})
    assert response.status_code==400
    assert response.json()["code"]=="confirmation-required"
    assert response.json()["message"]

def test_task_display_name_survives_workflow_loading(tmp_path):
    from shengshu_bot.workflow import TaskDefinitionLoader
    service=TaskDocumentService(tmp_path);service.create("demo","中文任务名称")
    assert TaskDefinitionLoader().load(tmp_path/"demo").name=="中文任务名称"

def test_comments_follow_nodes_after_reorder():
    before="workflows:\n  main:\n    steps:\n    - id: a # keep-a\n      type: noop\n    - id: b # keep-b\n      type: noop\n"
    after="workflows:\n  main:\n    steps:\n    - {id: b, type: noop}\n    - {id: a, type: noop}\n"
    result=preserve_comments(before,after)
    assert "id: a # keep-a" in result and "id: b # keep-b" in result
    assert result.index("id: b")<result.index("id: a")

@pytest.mark.parametrize("source",["__import__('os')","x.attr","[x for x in y]","missing + 1","matches('missing')","x ** 2","matches('entry', 1)"])
def test_expression_static_validation_rejects_unsafe_or_unknown(source):
    with pytest.raises(ExpressionError):ExpressionEvaluator.validate(source,{"x"},{"entry"})

@pytest.mark.parametrize("source",["int(x)+1","matches('entry') and x > 0","scene_is('scene.home')","not false","float('2.1') / 2"])
def test_expression_static_validation_accepts_supported(source):
    ExpressionEvaluator.validate(source,{"x"},{"entry"})

def test_event_snapshot_survives_slow_subscriber():
    from shengshu_bot.workbench.debug import RuntimeEventSink
    sink=RuntimeEventSink();q=sink.subscribe()
    sink.publish("workflow-enter",workflow="main")
    for i in range(40):sink.publish("node-after",node_id=f"n-{i}",variables={"x":i})
    assert q.qsize()==32
    snapshot=sink.snapshot()
    assert snapshot["call_stack"]==["main"] and snapshot["latest"]["node-after"]["variables"]=={"x":39}

def test_event_snapshot_keeps_latest_variables_per_frame_until_new_run():
    from shengshu_bot.workbench.debug import RuntimeEventSink
    sink=RuntimeEventSink()
    sink.publish("workflow-enter",task_id="task",workflow="main",frame_id="root",depth=1)
    sink.publish("node-after",node_id="set-root",node_type="set",variables={"same":1})
    sink.publish("workflow-enter",task_id="task",workflow="child",frame_id="child",depth=2)
    sink.publish("node-after",node_id="set-child",node_type="set",variables={"same":2})
    sink.publish("workflow-exit",task_id="task",workflow="child",frame_id="child",depth=2)
    frames={frame["frame_id"]:frame for frame in sink.snapshot()["variable_frames"]}
    assert frames["root"]["variables"]=={"same":1}
    assert frames["child"]["variables"]=={"same":2} and not frames["child"]["active"]
    sink.publish("run-started",run_id="next")
    assert sink.snapshot()["variable_frames"]==[]

def test_preprocessing_matches_preview_and_rejects_invalid_scale():
    import numpy as np
    from shengshu_bot.ocr.service import preprocess_image,OcrError
    image=np.zeros((10,20,3),np.uint8)
    assert preprocess_image(image,{"scale":2,"threshold":"otsu"}).shape==(20,40)
    with pytest.raises(OcrError):preprocess_image(image,{"scale":0})


def test_json_float_zero_is_serialized_as_yaml_float(client):
    import yaml
    doc=client.get("/api/v1/tasks/demo").json();raw=doc["raw"]
    raw["variables"]={"score":{"type":"float","default":0}}
    result=client.post("/api/v1/tasks/demo/preview",json={"source_revision":doc["revision"],"yaml_text":yaml.safe_dump(raw)})
    assert result.status_code==200,result.text
    assert type(yaml.safe_load(result.json()["yaml_text"])["variables"]["score"]["default"]) is float

def test_lowercase_boolean_literals_evaluate():
    from shengshu_bot.workflow.values import VariableStore
    evaluator=ExpressionEvaluator(VariableStore({}))
    assert evaluator.evaluate("true and not false") is True

def test_scene_choice_zero_is_not_treated_as_cancel():
    import threading
    from shengshu_bot.workbench.runs import ConfirmationBroker
    from shengshu_bot.workbench.debug import RuntimeEventSink
    sink=RuntimeEventSink();events=sink.subscribe();broker=ConfirmationBroker(sink,timeout=2);result=[]
    thread=threading.Thread(target=lambda:result.append(broker.choose_scene([{"id":"scene.a","score":.9}])))
    thread.start();event=events.get(timeout=2)
    broker.answer(event.payload["id"],True,choice=0);thread.join(timeout=2)
    assert result==[0]

def test_layout_rejects_business_fields(tmp_path):
    service=TaskDocumentService(tmp_path);doc=service.create("demo","演示")
    with pytest.raises(ValueError):service.commit("demo",doc.revision,doc.yaml_text,{"workflows":{}})
    assert service.load("demo").revision==doc.revision

@pytest.mark.parametrize("kind,data",[("swipe",{"start":{"x":900,"y":1}}),("click",{"target":{"selection":{"index":-1}}}),("ocr",{"preprocess":{"unexpected":True}}),("match",{"output":"text"})])
def test_nested_descriptor_validation(kind,data):
    from shengshu_bot.workflow import NodeTypeRegistry
    assert NodeTypeRegistry().validate(kind,data,{"text":"string"})

@pytest.mark.parametrize("threshold",[None,"none","otsu",0,128,255,"128"])
def test_ocr_numeric_threshold_is_valid(threshold):
    from shengshu_bot.workflow import NodeTypeRegistry
    assert not NodeTypeRegistry().validate("ocr",{"preprocess":{"threshold":threshold}}, {})

@pytest.mark.parametrize("threshold",[-1,256,True,1.5,"bad",{}])
def test_ocr_invalid_threshold_rejected(threshold):
    from shengshu_bot.workflow import NodeTypeRegistry
    assert NodeTypeRegistry().validate("ocr",{"preprocess":{"threshold":threshold}}, {})

def test_html_navigation_and_nested_parameter_coverage():
    from html.parser import HTMLParser
    from urllib.parse import urlsplit
    from shengshu_bot.workflow import NodeTypeRegistry
    class Page(HTMLParser):
        def __init__(self,text):super().__init__();self.ids=[];self.links=[];self.feed(text)
        def handle_starttag(self,tag,attrs):
            attrs=dict(attrs)
            if "id" in attrs:self.ids.append(attrs["id"])
            if tag=="a" and "href" in attrs:self.links.append(attrs["href"])
    root=Path(__file__).resolve().parents[1]/"specs/004-visual-workflow-editor"
    for file in root.glob("*.html"):
        page=Page(file.read_text(encoding="utf-8"));assert len(page.ids)==len(set(page.ids)),file
        for href in page.links:
            url=urlsplit(href)
            if url.scheme:continue
            target=file if not url.path else file.parent/url.path
            assert target.is_file(),(file,href)
            if url.fragment and target.suffix==".html":assert url.fragment in Page(target.read_text(encoding="utf-8")).ids,(file,href)
    # Historical spec04 links stay checked; live descriptor coverage belongs to spec05.
    text=(root.parent/"005-workflow-reuse-orchestration/yaml-configuration-guide.html").read_text(encoding="utf-8")
    for node in NodeTypeRegistry().list():
        assert f'id="descriptor-{node.type}"' in text
        for field in node.fields:
            for key in field.schema:assert field.name+"."+key in text or (field.name+"."+key).replace("<","&lt;").replace(">","&gt;") in text
