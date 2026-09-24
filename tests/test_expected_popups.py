"""任务作用域局域预期弹窗（expected_popups）：loader 解析、passive 不抢占、弹窗链终检排空、push/pop 生命周期。"""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from shengshu_bot.device import FakeDevice
from shengshu_bot.geometry import NormalizedRegion
from shengshu_bot.orchestration.interrupts import PopupDefinition
from shengshu_bot.orchestration.popup_handler import NestedPopupHandler
from shengshu_bot.runtime import RunMode, TaskContext, TaskStatus
from shengshu_bot.vision import TemplateSpec, VisionEngine
from shengshu_bot.workflow import TaskDefinitionLoader
from shengshu_bot.workflow.library import WorkflowLibrary
from shengshu_bot.workflow.loader import TaskValidationError
from shengshu_bot.workflow.executor import WorkflowError
from shengshu_bot.orchestration.task_runner import TaskRunner


# ---------- loader ----------

def _raw(anchor_rel='states/congrats.png'):
    return {
        'schema_version': 2, 'id': 't1', 'name': 'T1',
        'screen': {'width': 720, 'height': 1280},
        'variables': {}, 'templates': {},
        'workflows': {
            'main': {'steps': [{'id': 's1', 'type': 'noop'}]},
            'congrats-dismiss': {'steps': [{'id': 'd1', 'type': 'noop'}]},
        },
        'expected_popups': {
            'congrats-draw': {
                'name': '恭喜获得',
                'anchors': [{'file': anchor_rel, 'threshold': 0.9}],
                'anchor_mode': 'all',
                'dismiss_workflow': 'congrats-dismiss',
            },
        },
    }


def _write(tmp_path, raw, *, anchor_rel='states/congrats.png', anchor_exists=True):
    tmp_path.mkdir(parents=True, exist_ok=True)
    if anchor_exists:
        ap = tmp_path / anchor_rel
        ap.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(ap), np.full((24, 24, 3), 200, np.uint8))
    (tmp_path / 'task.yaml').write_text(yaml.safe_dump(raw), encoding='utf-8')


def test_loader_parses_expected_popups(tmp_path):
    _write(tmp_path, _raw())
    task = TaskDefinitionLoader().load(tmp_path)
    assert set(task.expected_popups) == {'congrats-draw'}
    d = task.expected_popups['congrats-draw']
    assert d.scope == 'task' and d.passive is True
    assert d.task == 't1' and d.workflow == 'congrats-dismiss'
    assert d.priority == 100 and d.stable_hits == 1
    assert d.cooldown_seconds == 1 and d.timeout_seconds == 30
    assert len(d.anchors) == 1 and d.anchor_mode == 'all'


def _raw_with(tmp_path, mutate):
    raw = _raw()
    mutate(raw)
    _write(tmp_path, raw)
    return raw


def _assert_error(tmp_path, raw, *fragments):
    with pytest.raises(TaskValidationError) as exc:
        TaskDefinitionLoader().load(tmp_path)
    joined = '\n'.join(exc.value.errors)
    for fragment in fragments:
        assert fragment in joined, exc.value.errors


def test_loader_reject_bad_popup_id(tmp_path):
    raw = _raw_with(tmp_path, lambda r: r['expected_popups'].update(
        {'Bad_Id': r['expected_popups'].pop('congrats-draw')}))
    _assert_error(tmp_path, raw, 'expected_popups.Bad_Id', 'kebab')


def test_loader_reject_missing_anchor_file(tmp_path):
    def mutate(r):
        r['expected_popups']['congrats-draw']['anchors'][0]['file'] = 'states/missing.png'
    raw = _raw_with(tmp_path, mutate)
    _assert_error(tmp_path, raw, 'anchors[0]', '不存在')


def test_loader_reject_dismiss_workflow_missing(tmp_path):
    def mutate(r):
        r['expected_popups']['congrats-draw']['dismiss_workflow'] = 'nope'
    raw = _raw_with(tmp_path, mutate)
    _assert_error(tmp_path, raw, 'dismiss_workflow')


def test_loader_reject_ocr_anchor(tmp_path):
    def mutate(r):
        r['expected_popups']['congrats-draw']['anchors'] = [{'ocr': 'x'}]
    raw = _raw_with(tmp_path, mutate)
    _assert_error(tmp_path, raw, '暂不支持 OCR 锚点')


def test_loader_reject_bad_values(tmp_path):
    def mutate(r):
        r['expected_popups']['congrats-draw']['stable_hits'] = 0
        r['expected_popups']['congrats-draw']['timeout_seconds'] = -1
    raw = _raw_with(tmp_path, mutate)
    _assert_error(tmp_path, raw, 'stable_hits', 'timeout_seconds')


def test_loader_no_expected_popups_is_optional(tmp_path):
    raw = _raw()
    raw.pop('expected_popups')
    _write(tmp_path, raw)
    task = TaskDefinitionLoader().load(tmp_path)
    assert task.expected_popups == {}


# ---------- handler 装配 ----------

def _write_simple_task(root, tid, workflows=('main',)):
    root.mkdir(parents=True, exist_ok=True)
    (root / 'task.yaml').write_text(yaml.safe_dump({
        'schema_version': 2, 'id': tid, 'name': tid,
        'screen': {'width': 720, 'height': 1280},
        'variables': {}, 'templates': {},
        'workflows': {w: {'steps': [{'id': w + '-s1', 'type': 'noop'}]} for w in workflows},
    }), encoding='utf-8')


class _StubArbiter:
    def __init__(self):
        self.submitted = []

    def submit(self, request, preempt=False):
        self.submitted.append(request)
        return False

    def complete_id(self, *_):
        pass


def _scoped(popup_id='a-popup', *, task='t1', workflow='congrats-dismiss', priority=100):
    return PopupDefinition(
        popup_id, priority, task, workflow,
        TemplateSpec(popup_id, Path('unused.png'), popup_id, NormalizedRegion(0, 0, 1, 1), 0.9),
        stable_hits=1, scope='task', passive=True)


def setup_handler(tmp_path, global_ids=('b-popup',)):
    library = WorkflowLibrary(tmp_path)
    _write_simple_task(tmp_path / 't1', 't1', ('main', 'congrats-dismiss'))
    _write_simple_task(tmp_path / 'b-task', 'b-task')

    def gdef(k):
        return PopupDefinition(
            k, 1000, 'b-task', 'main',
            TemplateSpec(k, Path('unused.png'), k, NormalizedRegion(0, 0, 1, 1), 0.9),
            stable_hits=1)

    globals_ = {k: gdef(k) for k in global_ids}
    present = set()

    class Recognizer:
        def detect(self, screen, defs, enabled):
            return [(defs[k], None) for k in enabled if k in present]

    arbiter = _StubArbiter()
    handler = NestedPopupHandler(
        globals_, library, Recognizer(), lambda: tuple(globals_),
        sleep=lambda _: None, arbiter=arbiter)
    context = TaskContext(
        FakeDevice([np.zeros((1280, 720, 3), np.uint8)]), VisionEngine(),
        RunMode.EXECUTE, 720, 1280, .01, [], tmp_path, workflow_library=library)
    return library, globals_, present, handler, context, arbiter


def test_passive_observe_does_not_enqueue_or_arbitrate(tmp_path):
    _library, _globals, present, handler, context, arbiter = setup_handler(tmp_path)
    a = _scoped()
    handler.push_scoped({'a-popup': a})
    present.add('a-popup')
    ready = handler.observe([(a, None)])
    assert ready == []
    assert handler.pending == {} and handler.episodes == {}
    assert arbiter.submitted == []


def test_chain_drains_passive_after_global_close(tmp_path):
    """核心 A-B 回归：全局 B 先处理，终检扫描露出 passive A 并排空，clean 后才结束。"""
    _library, _globals, present, handler, context, _arbiter = setup_handler(tmp_path)
    a = _scoped()
    handler.push_scoped({'a-popup': a})
    present.update({'b-popup', 'a-popup'})
    seen = []

    def invoke(definition):
        seen.append(definition.id)
        present.discard(definition.id)

    handler._drain(context, invoke, True)
    assert seen == ['b-popup', 'a-popup']
    assert not present and not handler.stack


def test_global_popup_handled_before_passive(tmp_path):
    """终检同时存在另一个全局弹窗 C 与 passive A：C 先处理、A 下一轮处理。"""
    _library, _globals, present, handler, context, _arbiter = setup_handler(
        tmp_path, global_ids=('b-popup', 'c-popup'))
    a = _scoped()
    handler.push_scoped({'a-popup': a})
    present.update({'c-popup', 'a-popup'})
    seen = []

    def invoke(definition):
        seen.append(definition.id)
        present.discard(definition.id)

    handler._drain(context, invoke, True)
    assert seen == ['c-popup', 'a-popup']
    assert not present


def test_push_pop_lifecycle_syncs_definitions(tmp_path):
    _library, globals_, _present, handler, _context, _arbiter = setup_handler(tmp_path)
    applied = []
    handler.on_definitions_applied = lambda value: applied.append(sorted(value))
    a = _scoped()
    handler.push_scoped({'a-popup': a})
    assert 'a-popup' in handler.definitions and 'a-popup' in handler.active_enabled()
    handler.observe([(a, None)])
    handler.pop_scoped(['a-popup'])
    assert 'a-popup' not in handler.definitions
    assert 'a-popup' not in handler.active_enabled()
    assert handler.hits == {} and handler.scoped_ids == set()
    assert applied[0] == sorted(['a-popup', *globals_])
    assert applied[-1] == sorted(globals_)


def test_push_conflicting_id_raises(tmp_path):
    _library, _globals, _present, handler, _context, _arbiter = setup_handler(tmp_path)
    with pytest.raises(WorkflowError) as exc:
        handler.push_scoped({'b-popup': _scoped('b-popup')})
    assert '冲突' in str(exc.value)
    assert 'b-popup' in handler.definitions and handler.definitions['b-popup'].scope == 'global'


def test_pop_preserves_global_definitions(tmp_path):
    _library, _globals, _present, handler, _context, _arbiter = setup_handler(tmp_path)
    handler.pop_scoped(['b-popup'])  # 全局 id 不得被 scoped pop 移除
    assert 'b-popup' in handler.definitions


# ---------- TaskRunner 边界 ----------

def test_task_runner_pushes_and_pops_scoped(tmp_path):
    _write(tmp_path, _raw())
    task = TaskDefinitionLoader().load(tmp_path)
    ctx = TaskContext(
        FakeDevice([np.zeros((1280, 720, 3), np.uint8)]), VisionEngine(),
        RunMode.EXECUTE, 720, 1280, .01, [], tmp_path,
        workflow_library=WorkflowLibrary(tmp_path))
    events = []

    class _FakeHandler:
        def push_scoped(self, defs):
            events.append(('push', sorted(defs)))

        def pop_scoped(self, ids):
            events.append(('pop', ids))

    fake = _FakeHandler()
    ctx.interrupt_push_scoped = fake.push_scoped
    ctx.interrupt_pop_scoped = fake.pop_scoped
    runner = TaskRunner(ctx, recover_before=False, recover_after=False)
    result = runner.run(task)
    assert result.status == TaskStatus.SUCCESS, result.message
    assert ('push', ['congrats-draw']) in events
    assert events[-1] == ('pop', ['congrats-draw'])
