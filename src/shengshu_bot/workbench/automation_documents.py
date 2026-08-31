import os
import shutil
from datetime import datetime
from threading import RLock
import yaml
from ..yaml_validation import strict_load
from .documents import revision,preserve_comments,ConflictError
from ..orchestration.config import parse_automation_config
from ..orchestration.interrupts import load_interrupts
from ..workflow.library import WorkflowLibrary
from ..workflow.parameters import main_arguments

class AutomationDocumentService:
    def __init__(self,config):self.config=config;self.lock=RLock()
    def load(self):
        path=self.config.automation_path
        text=path.read_text(encoding='utf-8') if path.exists() else ''
        raw=strict_load(text) if text else {'schema_version':1,'profiles':{'default':{'mode':'once','enabled_interrupts':[],'routine':[],'scheduled':[]}}}
        return {'revision':revision(text),'yaml_text':text,'raw':raw}
    def preview(self,source,text):
        current=self.load()
        if current['revision']!=source:raise ConflictError('执行方案已被修改，请重新加载')
        proposed=preserve_comments(current['yaml_text'],text) if current['yaml_text'] else text
        profiles=parse_automation_config(strict_load(proposed)).profiles
        library=WorkflowLibrary(self.config.tasks_path)
        interrupts=load_interrupts(self.config.interrupts_path)
        for profile in profiles.values():
            if not set(profile.enabled_interrupts)<=set(interrupts):raise ValueError('执行方案引用未知弹窗')
            for entry in (*profile.routine,*profile.scheduled):
                if hasattr(entry,'enabled') and not entry.enabled:continue
                task=library.resolve(entry.task);library.validate(task);main_arguments(task,entry.inputs)
        return {'revision':source,'yaml_text':proposed,'raw':strict_load(proposed)}
    def commit(self,source,text):
        with self.lock:
            proposed=self.preview(source,text)
            path=self.config.automation_path;path.parent.mkdir(parents=True,exist_ok=True)
            if path.exists():
                backup=path.parent/'.history'/datetime.now().strftime('%Y%m%d-%H%M%S-%f');backup.mkdir(parents=True)
                shutil.copy2(path,backup/path.name)
            temp=path.with_name('.'+path.name+'.tmp')
            try:
                temp.write_text(proposed['yaml_text'],encoding='utf-8')
                if self.load()['revision']!=source:raise ConflictError('执行方案在写入前被修改')
                os.replace(temp,path)
            finally:temp.unlink(missing_ok=True)
            return self.load()
