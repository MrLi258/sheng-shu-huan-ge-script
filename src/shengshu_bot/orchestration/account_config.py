from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from typing import Any
import yaml

LEGACY_ALIASES={'username':'login_name','password':'login_password','uuid':'account_uuid','server':'server'}

@dataclass(frozen=True)
class LifecycleBinding:
    task:str; workflow:str; inputs:dict[str,Any]; output:str|None=None; interrupts:tuple[str,...]=()

@dataclass(frozen=True)
class AccountLifecycle:
    schema_version:int
    graph:dict[str,Any]
    login:LifecycleBinding|None=None; identity:LifecycleBinding|None=None; logout:LifecycleBinding|None=None
    server:LifecycleBinding|None=None; bootstrap:LifecycleBinding|None=None

def _binding(raw, role, required=True):
    if raw is None and not required:return None
    if not isinstance(raw,dict) or not raw.get('task') or not raw.get('workflow'):raise ValueError(f'{role} 生命周期工作流必须指定 task 和 workflow')
    inputs=raw.get('inputs') or {}
    if not isinstance(inputs,dict):raise ValueError(f'{role}.inputs 必须为映射')
    for key,value in inputs.items():
        if isinstance(value,dict):
            if set(value)-{'account_field','literal'} or ('account_field' in value)==('literal' in value):raise ValueError(f'{role}.inputs.{key} 映射无效')
        elif isinstance(value,str) and value.startswith('account.') and not (value.startswith('account.fields.') or value in {'account.username','account.password','account.uuid','account.server'}):raise ValueError(f'{role}.inputs.{key} 账号字段引用无效')
    output=raw.get('output')
    if output is not None and not isinstance(output,str):raise ValueError(f'{role}.output 必须为字符串')
    interrupts=raw.get('interrupts') or []
    if not isinstance(interrupts,list) or any(not isinstance(item,str) for item in interrupts):raise ValueError(f'{role}.interrupts 必须为字符串列表')
    if len(interrupts)!=len(set(interrupts)):raise ValueError(f'{role}.interrupts 不能重复')
    return LifecycleBinding(str(raw['task']),str(raw['workflow']),{str(k):v for k,v in inputs.items()},output,tuple(interrupts))

def _validate_graph(raw, *, enforce_runtime=True):
    nodes=raw.get('nodes');entry=raw.get('entry') or raw.get('entry_node')
    if not isinstance(nodes,dict) or not entry or entry not in nodes:raise ValueError('v2 生命周期必须包含有效 entry 和 nodes')
    allowed={'workflow','identity-gate','plan','safe-exit','done','fail'}
    kinds={}
    for node_id,node in nodes.items():
        if not isinstance(node,dict) or node.get('kind',node.get('type')) not in allowed:raise ValueError(f'生命周期节点无效: {node_id}')
        kinds[node_id]=node.get('kind',node.get('type'))
        inputs=node.get('inputs') or {}
        if not isinstance(inputs,dict):raise ValueError(f'节点 {node_id}.inputs 必须为映射')
        interrupts=node.get('interrupts') or []
        if not isinstance(interrupts,list) or any(not isinstance(item,str) for item in interrupts):raise ValueError(f'节点 {node_id}.interrupts 必须为字符串列表')
        if len(interrupts)!=len(set(interrupts)):raise ValueError(f'节点 {node_id}.interrupts 不能重复')
        for name,mapping in inputs.items():
            if not isinstance(mapping,dict) or set(mapping)-{'account_field','literal'} or ('account_field' in mapping)==('literal' in mapping):
                raise ValueError(f'节点 {node_id}.inputs.{name} 必须使用 account_field 或 literal 映射')
        for target in (node.get('routes') or {}).values():
            if target not in nodes:raise ValueError(f'节点 {node_id} 路由目标不存在: {target}')
    if not enforce_runtime:return raw
    if not any((node.get('kind',node.get('type'))=='identity-gate') for node in nodes.values()):raise ValueError('生命周期必须包含 identity-gate')
    if not any((node.get('kind',node.get('type'))=='safe-exit') for node in nodes.values()):raise ValueError('生命周期必须包含 safe-exit')
    for node_id,node in nodes.items():
        if kinds[node_id]=='identity-gate' and node.get('output') is None:raise ValueError(f'身份门禁 {node_id} 必须指定 boolean 输出')
    seen=set();stack=[(entry,False,False,False)]
    while stack:
        node_id,identity,planned,safe=stack.pop()
        state=(node_id,identity,planned,safe)
        if state in seen:continue
        seen.add(state);kind=kinds[node_id];routes=nodes[node_id].get('routes') or {}
        if kind=='plan':
            if not identity:raise ValueError(f'账号方案 {node_id} 存在未通过身份核验的入口路径')
            planned=True;safe=False
        elif kind=='safe-exit' and planned:safe=True
        elif kind=='done':
            if not planned or not safe:raise ValueError(f'完成节点 {node_id} 存在未经过方案和安全退出的路径')
            continue
        elif kind=='fail':continue
        for result,target in routes.items():
            next_identity=(result=='true') if kind=='identity-gate' else identity
            stack.append((target,next_identity,planned,safe))
    return raw

def parse_account_lifecycle(raw, *, validate_runtime=True):
    if not isinstance(raw,dict) or raw.get('schema_version') not in (1,2):raise ValueError('账号生命周期配置 schema_version 必须为 1 或 2')
    if raw.get('schema_version')==2:
        return AccountLifecycle(2,_validate_graph(raw,enforce_runtime=validate_runtime))
    identity=_binding(raw.get('identity'),'identity')
    if not identity.output:raise ValueError('identity.output 必须指定 UUID 返回字段')
    return AccountLifecycle(1,{},_binding(raw.get('login'),'login'),identity,_binding(raw.get('logout'),'logout'),_binding(raw.get('server'),'server',False),_binding(raw.get('bootstrap'),'bootstrap',False))

def load_account_lifecycle(path:Path):
    if not path.is_file():raise FileNotFoundError('缺少账号生命周期配置')
    return parse_account_lifecycle(yaml.safe_load(path.read_text(encoding='utf-8')) or {})

def account_inputs(binding:LifecycleBinding, credentials:dict[str,Any]):
    if binding is None:return {}
    result={}
    for name,value in binding.inputs.items():
        if isinstance(value,dict) and 'literal' in value:result[name]=value['literal'];continue
        if isinstance(value,dict) and 'account_field' in value:
            key=str(value['account_field']);key=LEGACY_ALIASES.get(key,key);resolved=credentials.get(key,credentials.get(str(value['account_field'])))
        elif isinstance(value,str) and value.startswith('account.'):
            legacy=value.removeprefix('account.');key=legacy[7:] if legacy.startswith('fields.') else {'username':'login_name','password':'login_password','uuid':'account_uuid','server':'server'}.get(legacy,legacy);resolved=credentials.get(key,credentials.get(legacy))
        else:result[name]=value;continue
        if resolved is None or resolved == '':
            if key=='server':raise ValueError('账号未设置所选区服')
            raise ValueError(f'账号缺少字段: {key}')
        result[name]=resolved
    return result

def validate_binding_inputs(binding:LifecycleBinding, signature:dict[str,Any]|None, field_definitions:dict[str,Any]|None=None):
    """Validate a lifecycle mapping against the selected workflow contract.

    This deliberately validates the resolved value shape without resolving secrets;
    callers can use it during preview and only decrypt the referenced fields at run time.
    """
    signature=signature or {}
    field_definitions=field_definitions or {}
    unknown=set(binding.inputs)-set(signature)
    if unknown: raise ValueError(f"{binding.task}/{binding.workflow}: 未知输入参数: {', '.join(sorted(unknown))}")
    for name,mapping in binding.inputs.items():
        if isinstance(mapping,dict) and 'account_field' in mapping:
            key=str(mapping['account_field'])
            if key not in field_definitions and key not in LEGACY_FIELD_KEYS:
                raise ValueError(f"{binding.task}/{binding.workflow}.inputs.{name}: 账号字段不存在: {key}")
            field_type=(field_definitions.get(key) or {}).get('type')
            expected=(signature.get(name) or {}).get('type')
            if field_type and expected and not (field_type==expected or field_type=='integer' and expected=='float'):
                raise ValueError(f"{binding.task}/{binding.workflow}.inputs.{name}: 字段类型 {field_type} 与接口类型 {expected} 不兼容")
        elif isinstance(mapping,dict) and 'literal' in mapping:
            _validate_literal(mapping['literal'], (signature.get(name) or {}).get('type'), name)
        elif name not in signature:
            raise ValueError(f"{binding.task}/{binding.workflow}.inputs.{name}: 输入参数不存在")
    missing={name for name,spec in signature.items() if name not in binding.inputs and spec.get('required',True) and 'default' not in spec}
    if missing: raise ValueError(f"{binding.task}/{binding.workflow}: 缺少必填输入参数: {', '.join(sorted(missing))}")

LEGACY_FIELD_KEYS={'login_name','login_password','account_uuid','server','username','password','uuid'}

def _validate_literal(value, expected, label):
    if not expected:return value
    valid={'string':lambda v:type(v) is str,'integer':lambda v:type(v) is int,'float':lambda v:type(v) in (int,float) and not isinstance(v,bool),'boolean':lambda v:type(v) is bool}
    if expected not in valid or not valid[expected](value):raise ValueError(f"{label}: literal 需要 {expected}")
    return value

def graph_binding(node):
    return _binding({"task":node.get("task"),"workflow":node.get("workflow"),"inputs":node.get("inputs") or {},"output":node.get("output"),"interrupts":node.get("interrupts") or []},str(node.get("label") or node.get("id") or "node"))

def lifecycle_field_references(lifecycle:AccountLifecycle):
    """Return (field, node/role, parameter) references actually used by lifecycle paths."""
    bindings=[]
    if lifecycle.schema_version==2:
        nodes=lifecycle.graph.get('nodes',{});seen=set();pending=[lifecycle.graph.get('entry') or lifecycle.graph.get('entry_node')]
        while pending:
            node_id=pending.pop()
            if not node_id or node_id in seen:continue
            seen.add(node_id);node=nodes.get(node_id,{})
            if node.get('kind',node.get('type')) in {'workflow','identity-gate','safe-exit'}:bindings.append(graph_binding({**node,'id':node_id}))
            pending.extend((node.get('routes') or {}).values())
    else:
        bindings=[item for item in (lifecycle.login,lifecycle.identity,lifecycle.server,lifecycle.logout,lifecycle.bootstrap) if item]
    refs=[]
    for binding in bindings:
        for parameter,mapping in binding.inputs.items():
            if isinstance(mapping,dict) and 'account_field' in mapping:refs.append((str(mapping['account_field']),binding.workflow,parameter))
            elif isinstance(mapping,str) and mapping.startswith('account.'):
                alias=mapping.removeprefix('account.');key=alias[7:] if alias.startswith('fields.') else alias
                refs.append((LEGACY_ALIASES.get(key,key),binding.workflow,parameter))
    return refs

def account_fields_in(value):
    """Collect canonical account-field keys from arbitrary task/profile mappings."""
    found=set()
    def visit(item):
        if isinstance(item,dict):
            if 'account_field' in item: found.add(LEGACY_ALIASES.get(str(item['account_field']),str(item['account_field'])))
            for key,child in item.items():
                if key != 'account_field': visit(child)
        elif isinstance(item,list):
            for child in item: visit(child)
        elif isinstance(item,str) and item.startswith('account.'):
            key=item.removeprefix('account.')
            key=key[7:] if key.startswith('fields.') else key
            found.add(LEGACY_ALIASES.get(key,key))
    visit(value);return found

def run_lifecycle_graph(graph, credentials, execute, run_plan, *, rehearsal=False, continue_after_plan_failure=False, hold_after_incomplete_plan=False, on_node=None, on_node_after=None, max_steps=100, stop_requested=None):
    """Execute graph control only; device work remains in existing WorkflowExecutor."""
    nodes=graph["nodes"];current=graph.get("entry") or graph.get("entry_node");identity_ok=False;plan_seen=False;safe_after_plan=False;plan_result=None
    for step in range(max_steps):
        if stop_requested and stop_requested():raise RuntimeError("用户停止调试")
        node_id=current;node=nodes[current];kind=node.get("kind",node.get("type"));on_node and on_node(node_id,kind,step)
        routes=node.get("routes") or {}
        if kind in {"workflow","identity-gate","safe-exit"}:
            outputs=execute(graph_binding({**node,"id":current}),credentials) or {}
            if kind=="identity-gate":
                key=node.get("output")
                if key not in outputs or type(outputs[key]) is not bool:raise RuntimeError(f"身份门禁 {current} 必须返回 boolean 输出 {key}")
                identity_ok=(outputs[key] is True);route="true" if identity_ok else "false"
            elif node.get("output"):
                if node["output"] not in outputs:raise RuntimeError(f"节点 {current} 缺少路由输出 {node['output']}")
                route=str(outputs[node["output"]]).lower() if type(outputs[node["output"]]) is bool else str(outputs[node["output"]])
            else:route="success"
            if kind=="safe-exit" and plan_seen:safe_after_plan=True
            current=routes.get(route,routes.get("default"))
        elif kind=="plan":
            if not identity_ok:raise RuntimeError("账号方案前未通过身份门禁")
            plan_seen=True;safe_after_plan=False;plan_result=None if rehearsal else run_plan()
            if not rehearsal and hasattr(plan_result,"ok") and not plan_result.ok and not continue_after_plan_failure:raise RuntimeError(getattr(plan_result,"error","") or "账号方案执行失败")
            if hold_after_incomplete_plan and not rehearsal and hasattr(plan_result,"completion_done") and not plan_result.completion_done:
                return plan_result
            route="success";current=routes.get("success") or routes.get("next")
        elif kind=="done":
            if not plan_seen or not safe_after_plan:raise RuntimeError("账号完成路径未经过方案和安全退出")
            on_node_after and on_node_after(node_id,kind,step,"done")
            return plan_result
        elif kind=="fail":raise RuntimeError(str(node.get("message") or "生命周期进入失败节点"))
        on_node_after and on_node_after(node_id,kind,step,route if kind not in {'done','fail'} else kind)
        if not current or current not in nodes:raise RuntimeError(f"节点 {current or '(空)'} 不存在")
    raise RuntimeError(f"生命周期超过 {max_steps} 次跳转，已安全停止")
