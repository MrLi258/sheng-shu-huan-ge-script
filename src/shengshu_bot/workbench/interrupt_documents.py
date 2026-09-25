import re
import yaml
from ..yaml_validation import strict_load
from .automation_documents import AutomationDocumentService
from .documents import revision,ConflictError,preserve_comments,_file_sig
from ..orchestration.interrupts import load_interrupts
from ..workflow.library import WorkflowLibrary
from types import SimpleNamespace

class InterruptDocumentService(AutomationDocumentService):
    def __init__(self,config,popup_id):
        if not re.fullmatch('[a-z0-9][a-z0-9-]*',popup_id):raise ValueError('弹窗 ID 无效')
        path=(config.interrupts_path/popup_id/'interrupt.yaml').resolve()
        if not path.is_relative_to(config.interrupts_path.resolve()):raise ValueError('弹窗路径越界')
        self.original=config;self.popup_id=popup_id
        super().__init__(SimpleNamespace(automation_path=path))
    def load(self):
        path=self.config.automation_path
        sig=_file_sig(path) if path.exists() else None
        cached=getattr(self,'_load_cache',None)
        if cached is not None and cached[0]==sig:
            return cached[1]
        text=path.read_text(encoding='utf-8') if path.exists() else ''
        raw=strict_load(text) if text else {'schema_version':2,'id':self.popup_id,'task':'','workflow':'main','detection':{'file':'entry.png','threshold':.9},'stable_hits':2,'max_depth':8,'timeout_seconds':60,'cooldown_seconds':1}
        result={'revision':revision(text),'yaml_text':text,'raw':raw}
        self._load_cache=(sig,result)
        return result
    def preview(self,source,text):
        current=self.load()
        if current['revision']!=source:raise ConflictError('弹窗定义已修改')
        text=preserve_comments(current['yaml_text'],text) if current['yaml_text'] else text
        raw=strict_load(text)
        if not isinstance(raw,dict) or raw.get('id')!=self.popup_id:raise ValueError('弹窗 ID 不可更改')
        guard=getattr(self,'mutation_guard',None)
        if guard:guard(current['raw'],raw)
        parsed=load_interrupts(self.original.interrupts_path,{self.config.automation_path:raw})
        definition=parsed[self.popup_id]
        library=WorkflowLibrary(self.original.tasks_path);task=library.resolve(definition.task);library.validate(task,definition.workflow)
        signature=task.workflows[definition.workflow].interface
        if signature is not None:
            from ..workflow.parameters import bind_inputs
            bind_inputs(signature.get('inputs',{}),{})
        return {'revision':source,'yaml_text':text,'raw':raw}
