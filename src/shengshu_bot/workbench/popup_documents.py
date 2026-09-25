"""Self-contained popup workflow documents and detection properties."""
from pathlib import Path
import math
import os
import re
import secrets
import yaml

from ..yaml_validation import strict_load
from ..workflow import TaskDefinitionLoader,TaskValidationError
from ..workflow.library import WorkflowLibrary
from .documents import TaskDocumentService,ConflictError,revision


class PopupDocumentService(TaskDocumentService):
    filename='workflows.yaml'
    layout_filename='workflows.workflow.json'
    kind='popup'

    def __init__(self,popups_root,tasks_root,config=None):
        super().__init__(popups_root,config);self.library_root=tasks_root

    def _root(self,popup_id):
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]*',popup_id):raise ValueError('弹窗 ID 无效')
        root=(self.tasks_root/popup_id).resolve()
        if not root.is_relative_to(self.tasks_root):raise ValueError('弹窗路径越界')
        if not (root/'interrupt.yaml').is_file():raise FileNotFoundError('请先在工作流编辑器创建弹窗')
        return root

    def list_popups(self):
        sig=self._library_sig()
        with self._write_lock:
            hit=self._list_cache.get("popups")
            if hit is not None and hit[0]==sig:
                return hit[1]
        result=self._list_popups_uncached()
        with self._write_lock:
            self._list_cache["popups"]=(sig,result)
        return result

    def _list_popups_uncached(self):
        result=[]
        if not self.tasks_root.exists():return result
        for path in sorted(self.tasks_root.glob('*/interrupt.yaml')):
            try:
                if not path.resolve().is_relative_to(self.tasks_root.resolve()):raise ValueError('弹窗路径越界')
                raw=strict_load(path.read_text(encoding='utf-8')) or {};popup_id=path.parent.name
                legacy='task' in raw or 'detection' in raw
                if raw.get('id')!=popup_id:raise ValueError('弹窗 ID 与目录不一致')
                reason='旧式 task + workflow 弹窗已停止支持，请手动重建' if legacy else ('缺少识别锚点' if not raw.get('anchors') else ('缺少处理工作流' if not raw.get('workflow') else None))
                workflows=[];public_parameters={}
                if reason is None:
                    current=self.properties(popup_id)
                    self.preview_properties(popup_id,current['revision'],current['raw'])
                if (path.parent/self.filename).is_file():
                    task_raw=self.load(popup_id).raw;workflows=list(task_raw.get('workflows',{}));public_parameters=task_raw.get('user_parameters') or {}
                    public_parameters={k:{**v,'type':(task_raw.get('variables',{}).get(v.get('variable',k),{}).get('type','string'))} for k,v in public_parameters.items()}
                result.append({'id':popup_id,'name':raw.get('name') or popup_id,'workflow':raw.get('workflow'),'workflows':workflows,'public_parameters':public_parameters,'runnable':reason is None,'reason':reason,'draft':reason is not None,'legacy':legacy,'error':reason})
            except Exception as exc:
                reason=str(exc) or type(exc).__name__
                result.append({'id':path.parent.name,'name':path.parent.name,'workflows':[],'runnable':False,'reason':reason,'draft':True,'legacy':False,'error':reason})
        return result

    def create(self,popup_id,name=''):
        root=(self.tasks_root/popup_id).resolve()
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]*',popup_id) or not root.is_relative_to(self.tasks_root):raise ValueError('弹窗 ID 无效')
        if root.exists():raise ConflictError(f'弹窗已存在: {popup_id}')
        if not name.strip():raise ValueError('弹窗名称不能为空')
        root.mkdir(parents=True)
        manifest={'schema_version':2,'id':popup_id,'name':name.strip(),'anchors':[],'anchor_mode':'all','workflow':None,'stable_hits':2,'cooldown_seconds':1,'timeout_seconds':60,'max_depth':8,'priority':1000,'stackable':False}
        task={'schema_version':2,'id':popup_id+'-popup','name':name.strip()+'处理流程','screen':{'width':720,'height':1280},'variables':{},'templates':{},'workflows':{'main':{'steps':[]}}}
        try:
            (root/'interrupt.yaml').write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),encoding='utf-8')
            (root/self.filename).write_text(yaml.safe_dump(task,allow_unicode=True,sort_keys=False),encoding='utf-8')
            self._sig_cache.invalidate()
            return self.load(popup_id)
        except Exception:
            for path in root.glob('*'):path.unlink(missing_ok=True)
            root.rmdir();raise

    def properties(self,popup_id):
        text=(self._root(popup_id)/'interrupt.yaml').read_text(encoding='utf-8');raw=strict_load(text) or {}
        if 'task' in raw:raise ValueError('旧式 task + workflow 弹窗已停止支持，请手动重建')
        return {'revision':revision(text),'raw':raw}

    def preview_properties(self,popup_id,source,raw,pending_files=frozenset()):
        current=self.properties(popup_id)
        if current['revision']!=source:raise ConflictError('弹窗设置已修改，请重新加载')
        allowed={'schema_version','id','name','anchors','anchor_mode','workflow','poll_interval_seconds','stable_hits','cooldown_seconds','timeout_seconds','chain_timeout_seconds','max_depth','priority','stackable'}
        if not isinstance(raw,dict) or set(raw)-allowed or raw.get('id')!=popup_id or raw.get('schema_version')!=2:raise ValueError('弹窗设置字段无效')
        if not isinstance(raw.get('name'),str) or not raw['name'].strip():raise ValueError('弹窗名称不能为空')
        mode=str(raw.get('anchor_mode','all')).lower()
        if mode not in {'all','any'}:raise ValueError('anchor_mode 必须为 all 或 any')
        anchors=raw.get('anchors',[])
        if not isinstance(anchors,list):raise ValueError('anchors 必须为列表')
        from ..geometry import PixelRegion
        seen=set();root=self._root(popup_id)
        for anchor in anchors:
            if not isinstance(anchor,dict) or set(anchor)-{'file','threshold','region','ocr','condition'} or bool(anchor.get('file'))==bool(anchor.get('ocr')):raise ValueError('锚点必须配置 file 或 ocr 其中一种')
            if anchor.get('ocr'):
                if not (root/'ocr'/f"{anchor['ocr']}.yaml").is_file():raise ValueError(f"OCR 配方不存在: {anchor['ocr']}")
                continue
            path=(root/str(anchor.get('file',''))).resolve()
            if not path.is_relative_to(root) or (not path.is_file() and path not in pending_files) or path.suffix.lower()!='.png':raise ValueError('锚点图片不存在或路径越界')
            if path in seen:raise ValueError('锚点重复')
            seen.add(path)
            if not 0<float(anchor.get('threshold',.86))<=1:raise ValueError('锚点阈值须在 (0,1]')
            if anchor.get('region'):PixelRegion(**anchor['region']).validate(720,1280)
        workflow=raw.get('workflow') or None
        task=TaskDefinitionLoader().load_file(root/self.filename);self._workflow_library({task.id:task,('popup',popup_id):task}).validate(task)
        if workflow and workflow not in task.workflows:raise ValueError('处理工作流不存在')
        if workflow and task.workflows[workflow].interface:
            from ..workflow.parameters import bind_inputs
            bind_inputs(task.workflows[workflow].interface.get('inputs',{}),{})
        ints={'stable_hits':(1,100),'max_depth':(1,16),'priority':(-1000000,1000000)}
        for key,(minimum,maximum) in ints.items():
            value=raw.get(key,{'stable_hits':2,'max_depth':8,'priority':1000}[key])
            if type(value) is not int or not minimum<=value<=maximum:raise ValueError(f'{key} 无效')
        for key,default,positive in [('poll_interval_seconds',1,True),('cooldown_seconds',1,False),('timeout_seconds',60,True)]:
            value=raw.get(key,default)
            if type(value) not in (int,float) or not math.isfinite(value) or value<0 or positive and value<=0 or key=='poll_interval_seconds' and value>3600:raise ValueError(f'{key} 无效')
        if type(raw.get('stackable',False)) is not bool:raise ValueError('stackable 必须为布尔值')
        proposed={**raw,'name':raw['name'].strip(),'anchors':anchors,'anchor_mode':mode,'workflow':workflow,'stackable':raw.get('stackable',False)}
        guard=getattr(self,'properties_guard',None)
        if guard:guard(popup_id,current['raw'],proposed)
        reference_guard=getattr(self,'reference_guard',None)
        if reference_guard and (not anchors or not workflow):reference_guard(popup_id)
        return {'revision':source,'raw':proposed,'yaml_text':yaml.safe_dump(proposed,allow_unicode=True,sort_keys=False)}

    def save_properties(self,popup_id,source,raw):
        with self._write_lock:
            proposed=self.preview_properties(popup_id,source,raw);path=self._root(popup_id)/'interrupt.yaml';old=path.read_bytes()
            backup=path.parent/'.history'/('interrupt-'+secrets.token_hex(8));backup.mkdir(parents=True);(backup/'interrupt.yaml').write_bytes(old)
            temporary=path.with_name('.interrupt-'+secrets.token_hex(8)+'.tmp')
            try:
                temporary.write_text(proposed['yaml_text'],encoding='utf-8')
                if revision(path.read_text(encoding='utf-8'))!=source:raise ConflictError('弹窗设置已修改')
                os.replace(temporary,path)
            finally:temporary.unlink(missing_ok=True)
            self._sig_cache.invalidate()
            return self.properties(popup_id)

    def _validate(self,root,yaml_text,pending_files=frozenset()):
        raw=strict_load(yaml_text);current=strict_load((root/self.filename).read_text(encoding='utf-8'))
        if not isinstance(raw,dict) or raw.get('id')!=current.get('id'):raise TaskValidationError(['弹窗工作流文档 ID 不可更改'])
        task=TaskDefinitionLoader().load_raw(raw,root,pending_files=frozenset(Path(path).resolve() for path in pending_files),allow_static=False);self._workflow_library({task.id:task,('popup',root.name):task}).validate(task)
        workflow=self.properties(root.name)['raw'].get('workflow')
        if workflow and workflow not in task.workflows:raise TaskValidationError([f'弹窗仍绑定处理工作流 {workflow}'])
        if workflow and task.workflows[workflow].interface:
            from ..workflow.parameters import bind_inputs
            bind_inputs(task.workflows[workflow].interface.get('inputs',{}),{})
