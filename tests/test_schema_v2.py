from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from shengshu_bot.device import FakeDevice
from shengshu_bot.extensions import VisionFunctionRegistry, VisionFunctionResult, register_vision_function
from shengshu_bot.geometry import NormalizedRegion
from shengshu_bot.ocr import FixedOcrService, OcrResult
from shengshu_bot.runtime import RunMode, TaskContext, TaskStatus
from shengshu_bot.scenes import SceneCandidate, SceneCatalog, SceneDefinition, SceneLoader, SceneObservation, SceneRecognizer
from shengshu_bot.vision import VisionEngine
from shengshu_bot.workflow import TaskDefinitionLoader, TaskValidationError, WorkflowExecutor
from shengshu_bot.orchestration.task_runner import TaskRunner
from shengshu_bot.workflow.expressions import ExpressionError, ExpressionEvaluator
from shengshu_bot.workflow.values import ScreenPoint, ValueType, VariableDefinition, VariableError,VariableStore


def write_task(root: Path, steps: str, variables: str = "") -> Path:
    root.mkdir()
    (root / "task.yaml").write_text(
        "schema_version: 2\nid: demo\nname: 演示\nscreen: {width: 720, height: 1280}\n"
        f"variables:\n{variables or '  done: {type: boolean, default: false}'}\n"
        "templates: {}\nworkflows:\n  main:\n    steps:\n" + steps,
        encoding="utf-8",
    )
    return root


def context(screen=None, *, ocr=None, registry=None):
    image = screen if screen is not None else np.zeros((1280, 720, 3), np.uint8)
    return TaskContext(FakeDevice([image]), VisionEngine(), RunMode.EXECUTE, 720, 1280, .01, [], Path("screenshots/failures"), ocr_service=ocr, extension_registry=registry)


def test_variables_and_safe_expression():
    store = VariableStore({
        "text": VariableDefinition("text", ValueType.STRING, "12"),
        "n": VariableDefinition("n", ValueType.INTEGER, 2),
    })
    evaluator = ExpressionEvaluator(store)
    assert evaluator.evaluate("int(text) + n * 3") == 18
    assert evaluator.evaluate("n > 1 and len(text) == 2") is True
    with pytest.raises(ExpressionError):
        evaluator.evaluate("__import__('os').system('dir')")


@pytest.mark.parametrize('name', ['if-smelt', 'if', 'true', '2count'])
def test_loader_rejects_variable_names_that_expressions_cannot_reference(tmp_path, name):
    raw={'schema_version':2,'id':'bad-var','name':'非法变量','screen':{'width':720,'height':1280},'variables':{name:{'type':'boolean','default':False}},'templates':{},'workflows':{'main':{'steps':[]}}}
    with pytest.raises(TaskValidationError,match='变量名无效'):
        TaskDefinitionLoader().load_raw(raw,tmp_path)


def test_static_scalar_can_start_uninitialized_and_persist_between_runs(tmp_path):
    from datetime import datetime
    from shengshu_bot.orchestration.state import RuntimeStateStore
    task=TaskDefinitionLoader().load(write_task(tmp_path/'static',"      - {id: increment, type: set, variable: count, value: count + 1}\n","  count: {type: integer, static: true, default: 0}"))
    state=RuntimeStateStore();state.initialize_variables(task.id,task.variables,datetime.now())
    for expected in (1,2):
        ctx=context();result=WorkflowExecutor().run(task,ctx,variable_values=state.variable_values(task.id),on_variable_set=lambda name,value:state.set_variable(task.id,name,value,datetime.now()))
        assert result.status==TaskStatus.SUCCESS and state.variable_values(task.id)['count']==expected
    raw=yaml.safe_load((tmp_path/'static'/'task.yaml').read_text(encoding='utf-8'));raw['variables']['count'].pop('default')
    uninitialized=TaskDefinitionLoader().load_raw(raw,tmp_path/'static')
    with pytest.raises(VariableError,match='未初始化'):VariableStore(uninitialized.variables).get('count')
    with pytest.raises(TaskValidationError,match='Scene/Popup'):TaskDefinitionLoader().load_raw(raw,tmp_path/'static',allow_static=False)
    raw['user_parameters']={'count':{'variable':'count'}}
    with pytest.raises(TaskValidationError,match='static'):TaskDefinitionLoader().load_raw(raw,tmp_path/'static')
    raw['user_parameters']={};raw['workflows']['part']={'interface':{'locals':{'saved':{'type':'integer','static':True}}},'steps':[]}
    with pytest.raises(TaskValidationError,match='static 仅支持 Task 根变量'):TaskDefinitionLoader().load_raw(raw,tmp_path/'static')


def test_loader_rejects_v1_and_unsafe_while(tmp_path):
    task = tmp_path / "old"; task.mkdir()
    (task / "task.yaml").write_text("schema_version: 1\nid: old\n", encoding="utf-8")
    with pytest.raises(TaskValidationError, match="schema_version"):
        TaskDefinitionLoader().load(task)
    task2 = write_task(tmp_path / "loop", "      - {id: loop, type: while, body: []}\n")
    with pytest.raises(TaskValidationError, match="双上限"):
        TaskDefinitionLoader().load(task2)


def test_ocr_regex_defaults_and_conversion(tmp_path):
    variables = """  raw: {type: string, default: ""}
  confidence: {type: float, default: 0.0}
  accepted: {type: boolean, default: false}
  matched: {type: boolean, default: false}
  number_text: {type: string, default: "0"}
  number: {type: integer, default: 0}"""
    steps = """      - {id: read, type: ocr, output: raw, confidence_output: confidence, accepted_output: accepted}
      - id: extract
        type: regex
        input: raw
        pattern: '(?P<number>\\d+)'
        matched_output: matched
        groups:
          number: {output: number_text, default: "7"}
      - {id: convert, type: set, variable: number, value: 'int(number_text)'}
      - {id: finish, type: return, value: {status: completed}}
"""
    task = TaskDefinitionLoader().load(write_task(tmp_path / "ocr", steps, variables))
    ctx = context(ocr=FixedOcrService(OcrResult("无法识别", .2)))
    result = WorkflowExecutor().run(task, ctx)
    assert result.status == TaskStatus.COMPLETED
    assert ctx.variables.get("matched") is False
    assert ctx.variables.get("number") == 7


def test_nested_if_and_unconditional_while_break(tmp_path):
    variables = "  count: {type: integer, default: 0}"
    steps = """      - id: loop
        type: while
        max_iterations: 5
        max_duration_seconds: 2
        body:
          - {id: increment, type: set, variable: count, value: 'count + 1'}
          - id: stop
            type: if
            condition: 'count >= 2'
            then:
              - {id: leave, type: break}
            else:
              - {id: keep-going, type: noop}
      - {id: finish, type: return, value: {status: success}}
"""
    task = TaskDefinitionLoader().load(write_task(tmp_path / "control", steps, variables))
    ctx = context()
    assert WorkflowExecutor().run(task, ctx).status == TaskStatus.SUCCESS
    assert ctx.variables.get("count") == 2


def test_visual_function_outputs_are_task_specific(tmp_path):
    try:
        @register_vision_function(task="demo", name="locate-special", outputs={"chosen_point": "point", "label": "string"})
        def locate(call_context, inputs):
            return VisionFunctionResult.ok(chosen_point=ScreenPoint(20, 30, call_context.screen_revision), label="第一个")
    except ValueError:
        pass
    variables = """  point: {type: point}
  label: {type: string, default: ""}
  observed: {type: string, default: ""}
  confidence: {type: float, default: 0.0}
  accepted: {type: boolean, default: false}"""
    steps = """      - id: locate
        type: call
        function: locate-special
        outputs: {chosen_point: point, label: label}
      - {id: tap, type: click, target: {variable: point}}
      - {id: observe, type: ocr, output: observed, confidence_output: confidence, accepted_output: accepted}
      - {id: verify, type: assert, condition: 'label == "第一个"'}
"""
    task = TaskDefinitionLoader().load(write_task(tmp_path / "extension", steps, variables))
    ctx = context(ocr=FixedOcrService(OcrResult("ok", 1.0)), registry=VisionFunctionRegistry(discover=False))
    result = WorkflowExecutor().run(task, ctx)
    assert result.status == TaskStatus.SUCCESS
    assert ctx.device.actions == [("tap", 20, 30)]


def test_scene_loader_and_parent_contains(tmp_path):
    root = tmp_path / "scenes"
    home = root / "home"; child = root / "boss" / "national"
    (home / "anchors").mkdir(parents=True); (child / "anchors").mkdir(parents=True)
    rng = np.random.default_rng(7)
    home_anchor = rng.integers(0, 256, (18, 18, 3), dtype=np.uint8)
    child_anchor = rng.integers(0, 256, (20, 20, 3), dtype=np.uint8)
    cv2.imwrite(str(home / "anchors" / "home.png"), home_anchor)
    cv2.imwrite(str(child / "anchors" / "national.png"), child_anchor)
    (home / "scene.yaml").write_text(
        "schema_version: 2\nid: scene.boss\nname: 魔王\nanchors:\n  - {file: anchors/home.png, threshold: 0.99}\n",
        encoding="utf-8",
    )
    (child / "scene.yaml").write_text(
        "schema_version: 2\nid: scene.boss.national\nname: 本国魔王\nparent: scene.boss\nanchors:\n  - {file: anchors/national.png, threshold: 0.99}\n",
        encoding="utf-8",
    )
    screen = np.zeros((1280, 720, 3), np.uint8)
    screen[50:68, 40:58] = home_anchor
    screen[200:220, 300:320] = child_anchor
    recognizer = SceneRecognizer(VisionEngine(), SceneLoader().load(root))
    observation = recognizer.recognize(screen)
    assert observation.primary == "scene.boss.national"
    assert observation.candidates[0].path == ("scene.boss", "scene.boss.national")
    assert recognizer.contains(screen, "scene.boss")


def test_scene_anchor_mode_defaults_all_and_supports_any(tmp_path):
    root=tmp_path/'scenes'/'home';root.mkdir(parents=True)
    image=np.zeros((8,8,3),np.uint8);cv2.imwrite(str(root/'a.png'),image);cv2.imwrite(str(root/'b.png'),image)
    manifest={'schema_version':2,'id':'scene.home','name':'主页','anchors':[{'file':'a.png','threshold':.9},{'file':'b.png','threshold':.9}]}
    (root/'scene.yaml').write_text(yaml.safe_dump(manifest),encoding='utf-8')
    class Vision:
        def match(self,_screen,spec):
            from shengshu_bot.vision import MatchResult
            return MatchResult(spec.name,.95,(1,1),(0,0,2,2),spec.state) if spec.name.endswith(':0') else None
    assert SceneRecognizer(Vision(),SceneLoader().load(tmp_path/'scenes')).recognize(image).primary is None
    manifest['anchor_mode']='any';(root/'scene.yaml').write_text(yaml.safe_dump(manifest),encoding='utf-8')
    assert SceneRecognizer(Vision(),SceneLoader().load(tmp_path/'scenes')).recognize(image).primary=='scene.home'


def test_task_runner_uses_scene_owned_return_workflow(tmp_path):
    task_root = write_task(
        tmp_path / "route",
        "      - {id: main-finish, type: return, value: {status: success}}\n",
    )
    task = TaskDefinitionLoader().load(task_root)
    route_root = write_task(
        tmp_path / "scene-route",
        "      - {id: route-main, type: noop}\n",
    )
    route_text = (route_root / "task.yaml").read_text(encoding="utf-8")
    route_text += "  recover-from-boss:\n    steps:\n      - {id: route-step, type: noop}\n"
    (route_root / "task.yaml").write_text(route_text, encoding="utf-8")
    route_task = TaskDefinitionLoader().load(route_root)
    catalog = SceneCatalog({
        "scene.home": SceneDefinition("scene.home", "主页", None, ()),
        "scene.boss": SceneDefinition("scene.boss", "魔王", "scene.home", (), "recover-from-boss", route_task),
    })

    class SequenceMatcher:
        def __init__(self):
            self.catalog = catalog
            self.ids = iter(("scene.boss", "scene.home", "scene.home"))
        def recognize(self, screen, diagnostic_directory=None):
            scene_id = next(self.ids)
            return SceneObservation(scene_id, (SceneCandidate(scene_id, 1.0, (scene_id,)),), False)

    ctx = context()
    ctx.scene_matcher = SequenceMatcher()
    ctx.mode = RunMode.EXECUTE  # FakeDevice: verify actual route traversal, not a dry-run claim.
    assert TaskRunner(ctx).run(task).status == TaskStatus.SUCCESS


def test_task_runner_preserves_home_recovery_failure_causes(tmp_path):
    task=TaskDefinitionLoader().load(write_task(tmp_path/'home-errors','      - {id: fail, type: assert, condition: false, message: 原始工作流错误}\n'))
    class Recovery:
        def __init__(self,results):self.results=iter(results);self.calls=0
        def ensure_home(self,_context):self.calls+=1;return next(self.results)
    before=Recovery([False]);runner=TaskRunner(context());runner._recovery=lambda:before
    result=runner.run(task)
    assert result.message=='任务开始前未验证主页闭环' and before.calls==1
    after=Recovery([True,False]);runner=TaskRunner(context());runner._recovery=lambda:after
    result=runner.run(task)
    assert '原始工作流错误' in result.message and '无法根据场景路由恢复主页' in result.message and after.calls==2


def test_task_runner_retries_the_whole_scene_scan():
    class Recovery:
        def __init__(self):self.calls=0
        def ensure_home(self,_context):self.calls+=1;return self.calls==2
    recovery=Recovery();runner=TaskRunner(context(),recovery_attempts=2)
    assert runner._home(recovery,'unused') and recovery.calls==2
