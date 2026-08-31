"""Check guide links and run its two complete examples without real devices.

Run from the repository: .venv/Scripts/python.exe specs/005-workflow-reuse-orchestration/validate-user-guide.py
"""
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

import numpy as np
import yaml

from shengshu_bot.device import FakeDevice
from shengshu_bot.runtime import RunMode, TaskContext, TaskStatus
from shengshu_bot.vision import VisionEngine
from shengshu_bot.workflow import TaskDefinitionLoader, WorkflowExecutor
from shengshu_bot.workflow.descriptors import NodeTypeRegistry
from shengshu_bot.workflow.library import WorkflowLibrary


class GuideParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.links, self.images, self.chapters = [], [], [], []
        self.examples, self.example = {}, None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'id' in attrs:
            self.ids.append(attrs['id'])
        if tag == 'a':
            self.links.append(attrs.get('href', ''))
        if tag == 'img' and attrs.get('src'):
            assert attrs.get('alt'), 'Image needs alternative text'
            self.images.append(attrs['src'])
        if tag == 'section' and 'chapter' in attrs.get('class', '').split():
            self.chapters.append(attrs['id'])
        if tag == 'code' and 'data-example' in attrs:
            self.example = attrs['data-example']
            self.examples[self.example] = ''

    def handle_data(self, data):
        if self.example:
            self.examples[self.example] += data

    def handle_endtag(self, tag):
        if tag == 'code':
            self.example = None


def main():
    guide = Path(__file__).with_name('workbench-user-guide.html')
    parsed = GuideParser()
    parsed.feed(guide.read_text(encoding='utf-8'))
    assert not [key for key, count in Counter(parsed.ids).items() if count > 1], 'Duplicate IDs'
    assert parsed.chapters == ['environment', 'assets', 'editor', 'recognize', 'debug', 'scheduler', 'logs']
    assert {f'node-{node.type}' for node in NodeTypeRegistry().list()} <= set(parsed.ids)
    for href in parsed.links + parsed.images:
        target = urlsplit(href)
        if target.scheme or target.netloc:
            continue
        if target.path:
            assert (guide.parent / unquote(target.path)).is_file(), f'Missing file: {href}'
        elif target.fragment:
            assert unquote(target.fragment) in parsed.ids, f'Broken anchor: {href}'
    assert len(parsed.images) == 13
    text=guide.read_text(encoding='utf-8')
    assert {'assets-list','shared-header','scene-route'} <= set(parsed.ids)
    assert text.index('id="editor"') < text.index('id="scene-route"') < text.index('id="recognize"')
    for feature in ('保存并切换','另存为新素材','插入配方','动态 / 扩展引用','不修改工作流或变量'):
        assert feature in text, f'Missing current asset-management guidance: {feature}'
    for obsolete in ('当前没有离开前的未保存确认','当前仍需要有效选区','创建 / 编辑返回工作流'):
        assert obsolete not in text, f'Obsolete UI guidance: {obsolete}'
    assert set(parsed.examples) == {'shared-task', 'caller-task'}
    with TemporaryDirectory(prefix='guide-check-') as temporary:
        root = Path(temporary)
        for text in parsed.examples.values():
            raw = yaml.safe_load(text)
            folder = root / raw['id']
            folder.mkdir()
            (folder / 'task.yaml').write_text(text, encoding='utf-8')
            TaskDefinitionLoader().load(folder)
        caller = TaskDefinitionLoader().load(root / 'caller-guide')
        WorkflowLibrary(root).validate(caller)
        device = FakeDevice([np.zeros((1280, 720, 3), dtype=np.uint8)])
        context = TaskContext(device, VisionEngine(), RunMode.DRY_RUN, 720, 1280, .01, [], root / 'failures')
        result = WorkflowExecutor().run(caller, context, inputs={'purchase_exp_up_level': 2})
        assert result.status == TaskStatus.SUCCESS, result.message
        assert context.variables.get('answer') == 3
        assert context.variables.get('purchase_exp_up_level') == 2
        assert not device.actions, 'Guide examples must not send device actions'
    print(f'PASS: 7 chapters, 18 node types, {len(parsed.images)} images, {len(parsed.links)} links; function example returns 3 with zero device actions')


if __name__ == '__main__':
    main()
