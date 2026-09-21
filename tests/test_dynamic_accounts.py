import pytest
from shengshu_bot.accounts import AccountStore
from shengshu_bot.orchestration.account_config import parse_account_lifecycle, run_lifecycle_graph

def test_dynamic_secret_field_is_encrypted_and_redacted(tmp_path,monkeypatch):
    monkeypatch.setenv('SHENGSHU_ACCOUNT_KEY','test-key');store=AccountStore(tmp_path/'accounts.yaml')
    store.save_field({'key':'character','label':'角色','type':'string','unique':True})
    store.save_field({'key':'credential','label':'口令','type':'string','secret':True})
    account=store.save({'id':'one','name':'一号','fields':{'character':'hero'},'secret_values':{'credential':'top-secret'}})
    assert account.public(store.field_definitions)['secret_fields']['credential']=={'has_value':True}
    assert store.credentials('one')['credential']=='top-secret'
    assert 'top-secret' not in (tmp_path/'accounts.yaml').read_text(encoding='utf-8')

def test_legacy_compatibility_fields_do_not_leak_when_marked_secret(tmp_path,monkeypatch):
    monkeypatch.setenv('SHENGSHU_ACCOUNT_KEY','test-key');store=AccountStore(tmp_path/'accounts.yaml')
    store.save_field({'key':'login_name','label':'账号','type':'string','secret':True})
    store.save({'id':'one','name':'一号','secret_values':{'login_name':'hidden'}})
    public=store.list()[0].public(store.field_definitions)
    assert public['username']=='' and public['secret_fields']['login_name']=={'has_value':True}

def test_dynamic_unique_field(tmp_path):
    store=AccountStore(tmp_path/'accounts.yaml');store.save_field({'key':'role_id','label':'角色 ID','type':'string','unique':True})
    store.save({'id':'one','name':'一号','fields':{'role_id':'42'}})
    with pytest.raises(ValueError,match='已存在'):store.save({'id':'two','name':'二号','fields':{'role_id':'42'}})

def test_lifecycle_graph_routes_boolean_identity_and_requires_safe_exit():
    raw={'schema_version':2,'entry':'gate','nodes':{
        'gate':{'kind':'identity-gate','task':'life','workflow':'verify','output':'matched','routes':{'true':'plan','false':'fail'}},
        'plan':{'kind':'plan','routes':{'success':'exit'}},'exit':{'kind':'safe-exit','task':'life','workflow':'logout','routes':{'success':'done'}},
        'done':{'kind':'done'},'fail':{'kind':'fail'}}}
    graph=parse_account_lifecycle(raw).graph;calls=[]
    result=run_lifecycle_graph(graph,{},lambda binding,_:{'matched':True} if binding.workflow=='verify' else {},lambda:calls.append('plan') or 'ok')
    assert result=='ok' and calls==['plan']

def test_lifecycle_rejects_plan_path_that_bypasses_identity():
    raw={'schema_version':2,'entry':'start','nodes':{
        'start':{'kind':'workflow','task':'life','workflow':'detect','output':'page','routes':{'home':'plan','login':'gate'}},
        'gate':{'kind':'identity-gate','task':'life','workflow':'verify','output':'matched','routes':{'true':'plan','false':'fail'}},
        'plan':{'kind':'plan','routes':{'success':'exit'}},'exit':{'kind':'safe-exit','task':'life','workflow':'logout','routes':{'success':'done'}},
        'done':{'kind':'done'},'fail':{'kind':'fail'}}}
    with pytest.raises(ValueError,match='未通过身份核验'):parse_account_lifecycle(raw)

def test_rehearsal_skips_business_plan_but_runs_safe_exit():
    raw={'schema_version':2,'entry':'gate','nodes':{
        'gate':{'kind':'identity-gate','task':'life','workflow':'verify','output':'matched','routes':{'true':'plan','false':'fail'}},
        'plan':{'kind':'plan','routes':{'success':'exit'}},'exit':{'kind':'safe-exit','task':'life','workflow':'logout','routes':{'success':'done'}},
        'done':{'kind':'done'},'fail':{'kind':'fail'}}}
    calls=[]
    def execute(binding,_):
        calls.append(binding.workflow);return {'matched':True} if binding.workflow=='verify' else {}
    run_lifecycle_graph(parse_account_lifecycle(raw).graph,{},execute,lambda:pytest.fail('rehearsal must skip business plan'),rehearsal=True)
    assert calls==['verify','logout']

def test_identity_false_clears_previous_identity_state_before_plan():
    raw={'schema_version':2,'entry':'gate','nodes':{
        'gate':{'kind':'identity-gate','task':'life','workflow':'verify','output':'matched','routes':{'true':'again','false':'fail'}},
        'again':{'kind':'identity-gate','task':'life','workflow':'verify','output':'matched','routes':{'true':'plan','false':'plan'}},
        'plan':{'kind':'plan','routes':{'success':'exit'}},'exit':{'kind':'safe-exit','task':'life','workflow':'logout','routes':{'success':'done'}},
        'done':{'kind':'done'},'fail':{'kind':'fail'}}}
    values=iter((True,False))
    with pytest.raises(RuntimeError,match='账号方案前未通过身份门禁'):
        run_lifecycle_graph(raw,{},lambda *_:{'matched':next(values)},lambda:'plan')

def test_lifecycle_emits_after_callback_with_route():
    raw={'schema_version':2,'entry':'gate','nodes':{
        'gate':{'kind':'identity-gate','task':'life','workflow':'verify','output':'matched','routes':{'true':'plan','false':'fail'}},
        'plan':{'kind':'plan','routes':{'success':'exit'}},'exit':{'kind':'safe-exit','task':'life','workflow':'logout','routes':{'success':'done'}},
        'done':{'kind':'done'},'fail':{'kind':'fail'}}}
    after=[]
    run_lifecycle_graph(parse_account_lifecycle(raw).graph,{},lambda binding,_:{'matched':True},lambda:'ok',on_node_after=lambda *args:after.append(args))
    assert [(item[0],item[3]) for item in after]==[('gate','true'),('plan','success'),('exit','success'),('done','done')]

def test_literal_zero_and_false_are_preserved_and_typed():
    from shengshu_bot.orchestration.account_config import LifecycleBinding, account_inputs, validate_binding_inputs
    binding=LifecycleBinding('task','flow',{'count':{'literal':0},'enabled':{'literal':False}})
    validate_binding_inputs(binding,{'count':{'type':'integer'},'enabled':{'type':'boolean'}})
    assert account_inputs(binding,{}) == {'count':0,'enabled':False}

def test_lifecycle_stops_at_jump_limit_and_stop_request():
    graph={'entry':'loop','nodes':{'loop':{'kind':'workflow','task':'task','workflow':'flow','routes':{'success':'loop'}}}}
    with pytest.raises(RuntimeError,match='超过'):
        run_lifecycle_graph(graph,{},lambda *_:{},lambda:None,max_steps=100)
    with pytest.raises(RuntimeError,match='停止'):
        run_lifecycle_graph(graph,{},lambda *_:{},lambda:None,max_steps=100,stop_requested=lambda:True)
