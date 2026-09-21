import os
import re
import shutil
from datetime import datetime
from threading import RLock
import yaml
from ..yaml_validation import strict_load
from .documents import revision,preserve_comments,ConflictError
from ..orchestration.config import parse_automation_config,validate_complete_when
from ..workflow.library import WorkflowLibrary
from ..workflow.parameters import main_arguments

class AutomationDocumentService:
    def __init__(self,config):self.config=config;self.lock=RLock()
    def load(self):
        path=self.config.automation_path
        text=path.read_text(encoding='utf-8') if path.exists() else ''
        raw=strict_load(text) if text else {'schema_version':2,'profiles':{'default':{'name':'default','mode':'once','enabled_interrupts':[],'routine':[],'scheduled':[]}}}
        return {'revision':revision(text),'yaml_text':text,'raw':raw}
    def preview(self,source,text):
        current=self.load()
        if current['revision']!=source:raise ConflictError('执行方案已被修改，请重新加载')
        proposed=preserve_comments(current['yaml_text'],text) if current['yaml_text'] else text
        proposed=re.sub(r'(?m)^(\s+(?:- )?(?:start|end): )(\d{1,2}:\d{2})$',r'\1"\2"',proposed)
        profiles=parse_automation_config(strict_load(proposed)).profiles
        library=WorkflowLibrary.from_config(self.config)
        from .popup_documents import PopupDocumentService
        popups={item['id']:item for item in PopupDocumentService(self.config.interrupts_path,self.config.tasks_path).list_popups()}
        for profile in profiles.values():
            for popup_id in profile.enabled_interrupts:
                if popup_id not in popups:raise ValueError(f'执行方案引用未知弹窗: {popup_id}')
                if not popups[popup_id].get('runnable'):raise ValueError(f'执行方案引用不可运行弹窗 {popup_id}: {popups[popup_id].get("reason") or "配置无效"}')
                values=profile.interrupt_inputs.get(popup_id,{})
                if values:
                    popup_task=PopupDocumentService(self.config.interrupts_path,self.config.tasks_path).load(popup_id)
                    main_arguments(popup_task,values)
            routine={entry.task:entry for entry in profile.routine}
            for group in profile.round_sequence:
                for task_id in group['tasks']:
                    if task_id not in routine:raise ValueError(f'轮次序列只能引用普通任务: {task_id}')
            for entry in (*profile.routine,*profile.scheduled,*profile.random):
                if hasattr(entry,'enabled') and not entry.enabled:continue
                task=library.resolve(entry.task);library.validate(task);main_arguments(task,entry.inputs)
                if hasattr(entry,'complete_when'):validate_complete_when(task,entry.complete_when)
                if hasattr(entry,'anchor_template') and entry.anchor_template not in task.templates:raise ValueError(f'随机任务 {entry.task} 引用未知入口模板: {entry.anchor_template}')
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
