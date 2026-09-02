"""Check guide links and run its two complete examples without real devices.

Run from the repository: .venv/Scripts/python.exe specs/005-workflow-reuse-orchestration/validate-user-guide.py
"""
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit
import re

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
    constraints=guide.with_name('workflow-constraints-guide.html')
    contract_parser=GuideParser();contract_parser.feed(constraints.read_text(encoding='utf-8'))
    assert {f'node-{node.type}' for node in NodeTypeRegistry().list()} <= set(contract_parser.ids)
    assert {f'flow-{node.type}' for node in NodeTypeRegistry().list()} <= set(contract_parser.ids)
    assert {'contract','scope','paths','yaml','expressions','vision','scene','runtime','design-cases','node-flows','node-cases','repair'} <= set(contract_parser.ids)
    constraint_text=constraints.read_text(encoding='utf-8')
    cases=constraint_text.count('class="constraint-case"')
    assert cases >= 50 and constraint_text.count('class="good"') == cases and constraint_text.count('class="bad"') == cases
    assert constraint_text.count('class="nav-group"') >= 4 and constraint_text.count('class="nav-sub"') >= 20
    assert {'cases-document','cases-variables','cases-expressions','cases-control','cases-vision','cases-runtime'} <= set(contract_parser.ids)
    for required in ('上一个设备动作尚未通过新截图完成视觉验证','sleep/set/Regex/noop 不是视觉验证','string(int(remain) - 1)','各节点正确示例与错误示例','先等待 poll_interval_seconds（首次不立即检测）'):
        assert required in constraint_text, f'Missing workflow constraint example: {required}'
    for link in contract_parser.links+contract_parser.images:
        target=urlsplit(link)
        if target.scheme or target.netloc:continue
        if target.path:assert (guide.parent/unquote(target.path)).is_file(),link
        elif target.fragment:assert target.fragment in contract_parser.ids,link
    yaml_guide=guide.with_name('yaml-configuration-guide.html')
    yaml_parser=GuideParser();yaml_parser.feed(yaml_guide.read_text(encoding='utf-8'))
    descriptors=NodeTypeRegistry().list()
    assert {f'descriptor-{node.type}' for node in descriptors} <= set(yaml_parser.ids)
    for link in yaml_parser.links+yaml_parser.images:
        target=urlsplit(link)
        if target.scheme or target.netloc:continue
        if target.path:assert (guide.parent/unquote(target.path)).is_file(),link
        elif target.fragment:assert target.fragment in yaml_parser.ids,link
    documents={guide:'node-',constraints:'node-',yaml_guide:'descriptor-'}
    for path,prefix in documents.items():
        source=path.read_text(encoding='utf-8')
        for node in descriptors:
            match=re.search(rf'<article[^>]+id="{re.escape(prefix+node.type)}".*?</article>',source,re.S)
            assert match,f'{path.name}: missing {node.type}'
            if path==yaml_guide:
                for field in node.fields:assert field.name in match.group(),f'{path.name}: {node.type}.{field.name}'
    text=guide.read_text(encoding='utf-8')
    assert {'assets-list','shared-header','scene-route','capture-swipe','swipe-management'} <= set(parsed.ids)
    assert text.index('id="editor"') < text.index('id="scene-route"') < text.index('id="recognize"')
    for feature in ('保存并切换','另存为新素材','插入配方','动态 / 扩展引用','不修改工作流或变量'):
        assert feature in text, f'Missing current asset-management guidance: {feature}'
    for obsolete in ('当前没有离开前的未保存确认','当前仍需要有效选区','创建 / 编辑返回工作流'):
        assert obsolete not in text, f'Obsolete UI guidance: {obsolete}'
    for obsolete in ('上移 / 下移','保存 order 决定执行顺序','逗号分隔填该任务允许处理的弹窗 ID'):
        assert obsolete not in text, f'Obsolete scheduler guidance: {obsolete}'
    for current in ('schema_version: 2','priority','complete_when','static','全选全部','草稿或错误 Popup'):
        assert current in text or current in constraints.read_text(encoding='utf-8') or current in yaml_guide.read_text(encoding='utf-8'), f'Missing scheduler guidance: {current}'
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
    print(f'PASS: 7 chapters, {len(descriptors)} node types, {len(parsed.images)} images, {len(parsed.links)} links; function example returns 3 with zero device actions')


if __name__ == '__main__':
    main()
