import copy
import pytest
from shengshu_bot.workbench.clipboard import fragment_export, fragment_preview, check_fragment


SOURCE = dict(document='demo', kind='task', origin='http://localhost/')


def document(steps):
    return dict(schema_version=2, id='demo', name='Demo', screen=dict(width=720, height=1280), variables={}, templates={}, workflows={'main': {'steps': steps}, 'other': {'steps': []}})


def preview(tmp_path, raw, fragment, workflow='main', mappings=None, source=SOURCE, scope=None):
    return fragment_preview(raw, {}, fragment, workflow, scope or [], len(raw['workflows'][workflow]['steps']) if not scope else 0, mappings or {}, source, tmp_path, tmp_path)


def test_fragment_subtree_deduplicates_and_does_not_mutate(tmp_path):
    raw = document([{'id':'loop','type':'while','max_iterations':2,'max_duration_seconds':2,'body':[{'id':'stop','type':'break'}]}])
    before = copy.deepcopy(raw)
    fragment = fragment_export(raw, {'nodes':{'loop':{'note':'hello','x':123}}}, 'main', ['loop','stop'], SOURCE)
    result = preview(tmp_path, raw, fragment)
    assert result['issues'] == []
    assert result['insertedIds'] == ['loop-copy']
    assert result['raw']['workflows']['main']['steps'][1]['body'][0]['id'] == 'stop-copy'
    assert result['layout']['nodes']['loop-copy'] == {'note':'hello'}
    assert raw == before
    fragment = fragment_export(raw, {}, 'main', ['stop'], SOURCE)
    assert preview(tmp_path, raw, fragment)['issues']


def test_cross_scope_variables_are_explicit_and_ast_mapping_preserves_literals(tmp_path):
    raw = document([{'id':'set','type':'set','variable':'text','value':'string(count_value) + "count_value"'}])
    raw['variables'] = {'text': {'type':'string','default':''}, 'count_value': {'type':'integer','default':1}, 'unrelated': {'type':'string','default':'private'}}
    fragment = fragment_export(raw, {}, 'main', ['set'], SOURCE)
    assert 'unrelated' not in str(fragment)
    assert len(preview(tmp_path, raw, fragment, 'other')['issues']) == 2
    mappings = {'variable:text':{'mode':'create','target':'result'}, 'variable:count_value':{'mode':'create','target':'number'}}
    result = preview(tmp_path, raw, fragment, 'other', mappings)
    assert not result['issues']
    node = result['raw']['workflows']['other']['steps'][0]
    assert node['variable'] == 'result'
    assert 'string(number)' in node['value'] and 'count_value' in node['value']
    assert result['raw']['workflows']['other']['interface']['locals']['number']['type'] == 'integer'
    assert 'interface' not in raw['workflows']['other']


def test_cross_document_local_call_requires_confirmation(tmp_path):
    raw = document([{'id':'invoke','type':'call-workflow','workflow':'other'}])
    fragment = fragment_export(raw, {}, 'main', ['invoke'], SOURCE)
    target = {**SOURCE, 'document':'destination'}
    result = preview(tmp_path, raw, fragment, source=target)
    assert result['issues'][0]['kind'] == 'workflow'
    result = preview(tmp_path, raw, fragment, mappings={result['issues'][0]['key']:{'target':'other'}}, source=target)
    assert not result['issues']


def test_rejects_cross_branches_unknown_types_and_limits():
    raw = document([{'id':'if','type':'if','condition':'true','then':[{'id':'a','type':'noop'}],'else':[{'id':'b','type':'noop'}]}])
    with pytest.raises(ValueError, match='共同容器'):
        fragment_export(raw, {}, 'main', ['a','b'], SOURCE)
    fragment = fragment_export(raw, {}, 'main', ['a'], SOURCE)
    fragment['version'] = 9
    with pytest.raises(ValueError, match='版本'): check_fragment(fragment)
    fragment['version'] = 1
    fragment['nodes'][0]['type'] = 'untrusted-code'
    with pytest.raises((ValueError, KeyError)): check_fragment(fragment)


def test_repeated_paste_and_source_detach(tmp_path):
    raw = document([{'id':'step','type':'noop'}])
    fragment = fragment_export(raw, {'nodes':{'step':{'ocr_recipe':'sample'}}}, 'main', ['step'], SOURCE)
    target = {**SOURCE, 'kind':'scene'}
    assert preview(tmp_path, raw, fragment, source=target)['issues'][0]['kind'] == 'source'
    result = preview(tmp_path, raw, fragment, source=target, mappings={'ocr_recipe:step':{'mode':'detach'}})
    assert not result['issues']
    assert preview(tmp_path, result['raw'], fragment)['insertedIds'] == ['step-copy-2']
