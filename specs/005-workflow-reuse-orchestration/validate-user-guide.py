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
    for required in ('设备动作后允许继续执行或直接返回','sleep/set/Regex/noop 不会观察画面','string(int(remain) - 1)','各节点正确示例与错误示例','先等待 poll_interval_seconds（首次不立即检测）'):
        assert required in constraint_text, f'Missing workflow constraint example: {required}'
    for link in contract_parser.links+contract_parser.images:
        target=urlsplit(link)
        if target.scheme or target.netloc:continue
        if target.path:assert (guide.parent/unquote(target.path)).is_file(),link
        elif target.fragment:assert target.fragment in contract_parser.ids,link
    yaml_guide=guide.with_name('yaml-configuration-guide.html')
    yaml_parser=GuideParser();yaml_parser.feed(yaml_guide.read_text(encoding='utf-8'))
    for path, parser in ((guide, parsed), (constraints, contract_parser), (yaml_guide, yaml_parser)):
        source = path.read_text(encoding='utf-8')
        assert source.count('</html>') == 1 and not source.split('</html>', 1)[1].strip(), f'{path.name}: content after </html>'
        assert source.index('</main>') < source.index('</body>') < source.index('</html>'), f'{path.name}: invalid closing-tag order'
        duplicate_ids = [key for key, count in Counter(parser.ids).items() if count > 1]
        assert not duplicate_ids, f'{path.name}: duplicate IDs {duplicate_ids}'
        for required in ('#candidate-validation-policy', '#node-error-policy', '#error-boundaries'):
            assert required in parser.links, f'{path.name}: missing policy navigation {required}'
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
                article=match.group()
                for field in node.fields:
                    if field.name in {'on_error', 'candidate_validation', 'candidate_relocalize_radius_pixels'}:
                        assert field.name in source, f'{path.name}: missing shared field {field.name}'
                        continue
                    assert field.name in article,f'{path.name}: {node.type}.{field.name}'
                    if field.default != '__NO_DEFAULT__':
                        assert str(field.default).lower() in article.lower() or field.name in article,f'{path.name}: missing default {node.type}.{field.name}'
                    for choice in field.choices:assert choice in article,f'{path.name}: missing choice {node.type}.{field.name}={choice}'
    # Navigation must expose every registered node, not merely keep an orphaned descriptor.
    for path, prefix in documents.items():
        parser = GuideParser(); parser.feed(path.read_text(encoding='utf-8'))
        hrefs = set(parser.links)
        for node in descriptors:
            assert f'#{prefix}{node.type}' in hrefs, f'{path.name}: {node.type} missing from navigation/index'
    # The visual-value additions are nested schemas: a top-level field-name check cannot catch regressions here.
    for path in (guide, constraints, yaml_guide):
        source = path.read_text(encoding='utf-8')
        for required in ('候选 Match', 'match-list', 'for-each-match', 'relocalize_radius_pixels', 'candidate-progress', 'region.match', 'within.match'):
            assert required in source, f'{path.name}: missing current candidate rule {required}'
        for required in ('candidate_validation', 'candidate_relocalize_radius_pixels', 'recheck', 'relocalize', 'none', 'screen_revision', 'on_error', 'skip-node', 'skip-task', 'node-error-handled', '失败已跳过', '已跳过本次'):
            assert required in source, f'{path.name}: missing candidate/error policy {required}'
    yaml_text = yaml_guide.read_text(encoding='utf-8')
    for required in ('preprocess.color_filter', 'target.template', 'target.ocr', 'target.variable', 'recheck_ocr', 'candidates[-1]', 'len(boss_candidates)'):
        assert required in yaml_text, f'yaml-configuration-guide.html: missing nested schema guidance {required}'
    # Common node fields are documented once so the generated descriptor tables stay compact.
    common_policy = yaml_text + constraint_text + guide.read_text(encoding='utf-8')
    for required in ('id="node-error-policy"', 'id="error-boundaries"', 'on_error: fail', 'on_error: skip-node', 'on_error: skip-task'):
        assert required in common_policy, f'Missing shared node error policy: {required}'
    text=guide.read_text(encoding='utf-8')
    assert {'assets-list','shared-header','scene-route','capture-swipe','swipe-management'} <= set(parsed.ids)
    assert text.index('id="editor"') < text.index('id="scene-route"') < text.index('id="recognize"')
    for feature in ('保存并切换','另存为新素材','插入配方','动态 / 扩展引用','不修改工作流或变量'):
        assert feature in text, f'Missing current asset-management guidance: {feature}'
    for obsolete in ('当前没有离开前的未保存确认','当前仍需要有效选区','创建 / 编辑返回工作流'):
        assert obsolete not in text, f'Obsolete UI guidance: {obsolete}'
    for obsolete in ('上移 / 下移','保存 order 决定执行顺序','逗号分隔填该任务允许处理的弹窗 ID','动作后重新截图验证','每次设备动作后，下一次设备动作前必须','目标类型三选一','point 变量三选一'):
        assert obsolete not in text, f'Obsolete scheduler guidance: {obsolete}'
    all_guides='\n'.join(path.read_text(encoding='utf-8') for path in (guide,constraints,yaml_guide))
    for current in ('schema_version: 2','priority','complete_when','static','全选全部','草稿或错误 Popup','color_filter','3×3','accepted and matched','recheck_ocr','点击前重新 OCR','OCR 配方','input-text','round_sequence','随机任务','定时任务','Scene 重试','外观'):
        assert current in all_guides, f'Missing current feature guidance: {current}'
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
