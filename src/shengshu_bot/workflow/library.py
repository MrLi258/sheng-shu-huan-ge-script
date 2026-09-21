"""A per-run snapshot of task definitions and their checked call graph."""
import re
import yaml
from ..yaml_validation import strict_load
import hashlib
import json
from pathlib import Path
from .loader import TaskDefinitionLoader, TaskValidationError
from .expressions import ExpressionEvaluator

def walk(steps):
    for node in steps:
        yield node
        for children in node.children.values(): yield from walk(children)

class WorkflowLibrary:
    def __init__(self, root: Path, overrides=None, *, scenes_root: Path | None=None, popups_root: Path | None=None):
        self.root=root.resolve();parent=self.root.parent
        self.roots={'task':self.root,'scene':(scenes_root or parent/'scenes').resolve(),'popup':(popups_root or parent/'interrupts').resolve()}
        self.tasks={};self.documents={}
        for key,value in (overrides or {}).items():self.tasks[self._key(*key) if isinstance(key,tuple) else key]=value

    @classmethod
    def from_config(cls,config,overrides=None):
        return cls(config.tasks_path,overrides,scenes_root=config.scenes_path,popups_root=config.interrupts_path)

    @staticmethod
    def _key(kind,name):return name if kind=='task' else f'{kind}:{name}'

    def resolve(self, name, kind='task'):
        if kind not in self.roots:raise TaskValidationError(['目标文档类型无效'])
        pattern=r'scene(?:\.[a-z0-9][a-z0-9-]*)+' if kind=='scene' else r'[a-z0-9][a-z0-9-]*'
        if not isinstance(name,str) or not re.fullmatch(pattern,name): raise TaskValidationError(['目标文档 ID 无效'])
        relative=Path(*name.split('.')[1:]) if kind=='scene' else Path(name)
        path=(self.roots[kind]/relative).resolve();key=self._key(kind,name)
        if not path.is_relative_to(self.roots[kind]): raise TaskValidationError(['目标文档路径越界'])
        if key not in self.tasks:
            filename='task.yaml' if kind=='task' else 'workflows.yaml';document=(path/filename).resolve()
            if not document.is_relative_to(path):raise TaskValidationError(['工作流文档路径越界'])
            text=document.read_text(encoding='utf-8');raw=strict_load(text)
            self.tasks[key]=TaskDefinitionLoader().load_raw(raw,path,allow_static=kind=='task')
            layout={}
            layout_name='task.workflow.json' if kind=='task' else 'workflows.workflow.json'
            if (path/layout_name).is_file():
                if not (path/layout_name).resolve().is_relative_to(path):raise TaskValidationError(['工作流布局路径越界'])
                try:layout=json.loads((path/layout_name).read_text(encoding='utf-8'))
                except (ValueError,OSError):pass
            self.documents[key]={'raw':raw,'layout':layout,'revision':hashlib.sha256(text.encode()).hexdigest(),'kind':kind,'id':name}
        return self.tasks[key]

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
            from .parameters import workflow_variables
            from .contracts import return_errors
            current=owner.workflows[name]
            variables=workflow_variables(owner.variables,name,current.interface)
            errors=return_errors(current,variables)
            if errors:raise TaskValidationError(errors)
            for node in walk(current.steps):
                if node.type!='call-workflow':continue
                target=self.resolve(node.data['task'],node.data.get('document_kind','task')) if node.data.get('task') else owner
                target_name=node.data['workflow']
                if target_name not in target.workflows: raise TaskValidationError([f'{owner.id}/{node.id}: 目标工作流不存在'])
                signature=target.workflows[target_name].interface
                signature=signature or {}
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
