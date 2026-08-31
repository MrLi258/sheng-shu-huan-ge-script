"""A per-run snapshot of task definitions and their checked call graph."""
import re
import yaml
from ..yaml_validation import strict_load
import hashlib
import json
from pathlib import Path
from .loader import TaskDefinitionLoader, TaskValidationError
from .parameters import declarations
from .expressions import ExpressionEvaluator

def walk(steps):
    for node in steps:
        yield node
        for children in node.children.values(): yield from walk(children)

class WorkflowLibrary:
    def __init__(self, root: Path, overrides=None):
        self.root=root.resolve();self.tasks=dict(overrides or {});self.documents={}

    def resolve(self, name):
        if not isinstance(name,str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]*',name): raise TaskValidationError(['目标任务 ID 无效'])
        path=(self.root/name).resolve()
        if not path.is_relative_to(self.root): raise TaskValidationError(['目标任务路径越界'])
        if name not in self.tasks:
            if not (path/'task.yaml').resolve().is_relative_to(path):raise TaskValidationError(['任务文档路径越界'])
            text=(path/'task.yaml').read_text(encoding='utf-8');raw=strict_load(text)
            self.tasks[name]=TaskDefinitionLoader().load_raw(raw,path)
            layout={}
            if (path/'task.workflow.json').is_file():
                if not (path/'task.workflow.json').resolve().is_relative_to(path):raise TaskValidationError(['任务布局路径越界'])
                try:layout=json.loads((path/'task.workflow.json').read_text(encoding='utf-8'))
                except (ValueError,OSError):pass
            self.documents[name]={'raw':raw,'layout':layout,'revision':hashlib.sha256(text.encode()).hexdigest()}
        return self.tasks[name]

    def validate(self, task, workflow=None):
        # The root may be a Scene document, so key by actual directory as well as ID.
        visited={}
        def visit(owner,name,stack=()):
            key=(str(owner.root),name)
            if key in stack: raise TaskValidationError(['工作流递归调用: '+str((*stack,key))])
            if len(stack)>=16: raise TaskValidationError(['工作流调用超过16层'])
            if name not in owner.workflows: raise TaskValidationError([f'{owner.id}/{name}: 工作流不存在'])
            if key in visited:
                if len(stack)+visited[key]>16:raise TaskValidationError(['工作流调用超过16层'])
                return visited[key]
            height=1
            current=owner.workflows[name];variables=dict(owner.variables)
            if current.interface is not None:
                variables.update(declarations(current.interface.get('inputs',{}),'inputs'))
                variables.update(declarations(current.interface.get('locals',{}),'locals'))
            for node in walk(current.steps):
                if node.type=='return' and current.interface is not None:
                    expected=current.interface.get('outputs',{});provided=(node.data.get('value') or {}).get('outputs',{})
                    if set(expected)!=set(provided):raise TaskValidationError([f'{owner.id}/{name}/{node.id}: 返回字段与接口不一致'])
                    for parameter,expression in provided.items():
                        kind=expected[parameter]['type'];actual=ExpressionEvaluator.result_types(expression,variables)
                        if not actual<=({'integer','float'} if kind=='float' else {kind}):raise TaskValidationError([f'{owner.id}/{name}/{node.id}: 返回 {parameter} 类型不一致'])
                if node.type!='call-workflow':continue
                target=self.resolve(node.data['task']) if node.data.get('task') else owner
                target_name=node.data['workflow']
                if target_name not in target.workflows: raise TaskValidationError([f'{owner.id}/{node.id}: 目标工作流不存在'])
                signature=target.workflows[target_name].interface
                if signature is None:
                    if node.data.get('task') or node.data.get('inputs') or node.data.get('outputs'): raise TaskValidationError([f'{node.id}: 目标必须声明函数接口'])
                else:
                    inputs=signature.get('inputs',{});supplied=node.data.get('inputs') or {}
                    missing={k for k,v in inputs.items() if 'default' not in v and v.get('required',True)}-set(supplied)
                    if missing or set(supplied)-set(inputs):raise TaskValidationError([f'{node.id}: 输入参数缺失/未知 {missing or set(supplied)-set(inputs)}'])
                    for parameter,expression in supplied.items():
                        expected=inputs[parameter]['type']
                        actual=ExpressionEvaluator.result_types(expression,variables)
                        if not actual <= ({'integer','float'} if expected=='float' else {expected}):
                            raise TaskValidationError([f'{owner.id}/{name}/{node.id}: 输入 {parameter} 需要 {expected}，表达式类型为 {actual}'])
                    outputs=signature.get('outputs',{})
                    for key_,variable in (node.data.get('outputs') or {}).items():
                        if key_ not in outputs or variable not in variables or variables[variable].type.value!=outputs[key_]['type']:raise TaskValidationError([f'{node.id}: 输出 {key_} 类型或绑定无效'])
                height=max(height,1+visit(target,target_name,(*stack,key)))
            visited[key]=height
            return height
        for name in ([workflow] if workflow else task.workflows):visit(task,name)
