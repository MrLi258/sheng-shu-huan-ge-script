"""Shared scalar contract validation for workflow calls and user-facing inputs."""
import math
import keyword
import re
from .values import ValueType, VariableDefinition, VariableStore

SCALARS = {'string':'','integer':0,'float':0.0,'boolean':False}
_VARIABLE_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')

def valid_variable_name(name):
    return isinstance(name,str) and _VARIABLE_NAME.fullmatch(name) is not None and not keyword.iskeyword(name) and name.lower() not in {'true','false','none','null'}

def scalar(value, kind, label):
    if kind not in SCALARS: raise ValueError(f'{label}: 仅支持标量类型')
    if kind=='float' and type(value) is int: value=float(value)
    if not VariableStore._valid(value, ValueType(kind)) or (type(value) is float and not math.isfinite(value)):
        raise ValueError(f'{label}: 需要 {kind}')
    return value

def declarations(raw, label, *, local=False):
    if not isinstance(raw,dict): raise ValueError(f'{label}: 必须为映射')
    result={}
    for name,spec in raw.items():
        if not valid_variable_name(name) or not isinstance(spec,dict): raise ValueError(f'{label}: 参数声明无效')
        if 'static' in spec:raise ValueError(f'{label}.{name}: static 仅支持 Task 根变量')
        kind=spec.get('type')
        if local and kind not in SCALARS:
            default=spec.get('default',SCALARS.get(kind))
            VariableStore({name:VariableDefinition(name,ValueType(kind),default)})
        else:
            default=scalar(spec.get('default',SCALARS.get(kind)),kind,f'{label}.{name}')
        if 'required' in spec and type(spec['required']) is not bool:raise ValueError(f'{label}.{name}: required 必须为布尔值')
        result[name]=VariableDefinition(name,ValueType(kind),default)
    return result


def workflow_variables(task_variables, name, signature):
    """One lexical scope; outputs are a contract, not storage declarations."""
    signature=signature or {}
    result=dict(task_variables) if name=='main' else {}
    for group in ('inputs','locals'):
        entries=declarations(signature.get(group,{}),group,local=group=='locals')
        overlap=set(result)&set(entries)
        if overlap:raise ValueError(f'{name}: 同一作用域重复声明: {", ".join(sorted(overlap))}')
        result.update(entries)
    declarations(signature.get('outputs',{}),'outputs')
    return result

def bind_inputs(signature, supplied):
    if not isinstance(supplied,dict): raise ValueError('inputs 必须为映射')
    if set(supplied)-set(signature): raise ValueError(f'未知参数: {set(supplied)-set(signature)}')
    result={}
    for name,spec in signature.items():
        if name not in supplied and 'default' not in spec and spec.get('required',True): raise ValueError(f'缺少必填参数: {name}')
        result[name]=scalar(supplied.get(name,spec.get('default',SCALARS[spec['type']])),spec['type'],name)
    return result

def main_arguments(task,supplied=None):
    """A signed main receives initialized task variables, including public overrides."""
    values={name:definition.default for name,definition in task.variables.items()}
    values.update(user_values(task,supplied))
    signature=task.workflows['main'].interface
    if signature is None:return {}
    inputs=signature.get('inputs',{})
    return bind_inputs(inputs,{key:values[key] for key in inputs if key in values})

def user_values(task, supplied=None, validate_only=False):
    supplied={} if supplied is None else supplied
    if not isinstance(supplied,dict) or set(supplied)-set(task.user_parameters): raise ValueError('未知用户参数或参数不是映射')
    result={}
    for name,spec in task.user_parameters.items():
        variable=spec.get('variable',name);definition=task.variables[variable]
        missing_required=spec.get('required',False) and name not in supplied and 'default' not in spec
        if missing_required and not validate_only: raise ValueError(f'缺少必填参数: {name}')
        value=scalar(supplied.get(name,spec.get('default',definition.default)),definition.type.value,name)
        choices=spec.get('choices',[])
        if not isinstance(choices,list):raise ValueError(f'{name}: choices 必须为列表')
        for choice in choices:scalar(choice,definition.type.value,name)
        if 'required' in spec and type(spec['required']) is not bool:raise ValueError(f'{name}: required 必须为布尔值')
        for bound in ('minimum','maximum'):
            if bound in spec:
                if definition.type.value not in {'integer','float'}:raise ValueError(f'{name}: 仅数值类型允许范围')
                scalar(spec[bound],definition.type.value,name)
        if 'minimum' in spec and 'maximum' in spec and spec['minimum']>spec['maximum']:raise ValueError(f'{name}: 最小值大于最大值')
        if validate_only and missing_required:continue
        if choices and value not in choices: raise ValueError(f'{name}: 不在允许选项内')
        if 'minimum' in spec and value<spec['minimum'] or 'maximum' in spec and value>spec['maximum']: raise ValueError(f'{name}: 超出允许范围')
        result[variable]=value
    return result
