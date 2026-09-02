import copy
import pytest
import yaml
from shengshu_bot.workflow import TaskDefinitionLoader
from shengshu_bot.workflow.scope_review import scope_review
from shengshu_bot.workbench.documents import TaskDocumentService


def raw(steps):
    return dict(schema_version=2,id='contract',name='契约',screen=dict(width=720,height=1280),variables={},templates={},workflows={'main':{'steps':[]},'part':{'interface':{'outputs':{'result':{'type':'boolean'}}},'steps':steps}})


RETURN={'id':'finish','type':'return','value':{'outputs':{'result':'true'}}}


@pytest.mark.parametrize('steps',[
    [],
    [{'id':'branch','type':'if','condition':'true','then':[RETURN]}],
    [{'id':'loop','type':'while','max_iterations':1,'max_duration_seconds':1,'body':[RETURN]}],
    [{'id':'stop','type':'fail'},RETURN],
])
def test_missing_normal_return_is_rejected_on_load(tmp_path,steps):
    with pytest.raises(ValueError,match='返回'):TaskDefinitionLoader().load_raw(raw(steps),tmp_path)


def test_branch_return_or_failure_and_exact_types(tmp_path):
    doc=raw([{'id':'branch','type':'if','condition':'true','then':[RETURN],'else':[{'id':'bad','type':'fail'}]}])
    TaskDefinitionLoader().load_raw(doc,tmp_path)
    doc['workflows']['part']['steps'][0]['then']=[{'id':'finish','type':'return','value':{'outputs':{'wrong':'true'}}}]
    with pytest.raises(ValueError,match='返回字段'):TaskDefinitionLoader().load_raw(doc,tmp_path)


def test_visual_locals_and_strict_outer_scope(tmp_path):
    doc=raw([RETURN]);doc['variables']={'outer':{'type':'integer','default':3}}
    doc['workflows']['part']['interface']['locals']={'point':{'type':'point'},'matches':{'type':'match-list'},'confidence':{'type':'float','default':0}}
    TaskDefinitionLoader().load_raw(doc,tmp_path)
    doc['workflows']['part']['steps'].insert(0,{'id':'read','type':'assert','condition':'outer == 3'})
    with pytest.raises(ValueError,match='outer'):TaskDefinitionLoader().load_raw(doc,tmp_path)


def test_invalid_document_editable_and_scope_review_does_not_write(tmp_path):
    doc=raw([{'id':'assign','type':'set','variable':'local','value':1},RETURN])
    doc['variables']={'local':{'type':'integer'},'unclear':{'type':'integer'}}
    doc['workflows']['part']['steps'].insert(0,{'id':'read','type':'assert','condition':'unclear == 0'})
    root=tmp_path/'contract';root.mkdir();path=root/'task.yaml';text=yaml.safe_dump(doc);path.write_text(text,encoding='utf-8')
    result=TaskDocumentService(tmp_path).load('contract')
    assert result.diagnostics and path.read_text(encoding='utf-8')==text
    review=result.scope_review
    assert review['raw']['workflows']['part']['interface']['locals']['local']=={'type':'integer'}
    assert any(x['variable']=='unclear' for x in review['issues'])
    assert 'local' in doc['variables']
    with pytest.raises(ValueError):TaskDocumentService(tmp_path).preview('contract',result.revision,text)


def test_scope_review_ignores_business_strings(tmp_path):
    doc=raw([{'id':'assign','type':'set','variable':'text','value':'"outer"'},RETURN])
    doc['variables']={'outer':{'type':'integer'},'text':{'type':'string'}}
    result=scope_review(doc)
    assert not any(r['variable']=='outer' for r in result['references'])
    assert 'outer' in result['raw']['variables']
