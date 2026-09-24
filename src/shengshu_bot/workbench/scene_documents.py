"""Scene workflow documents use the same revision, backup and atomic-save path."""
import yaml
from ..yaml_validation import strict_load
import os
import secrets
from .documents import TaskDocumentService, revision, ConflictError
from ..collector import scene_id_to_relative_directory
from ..workflow import TaskDefinitionLoader, TaskValidationError
from ..workflow.library import WorkflowLibrary
from ..scenes import SceneLoader
from ..scenes.loader import scene_manifest_paths

class SceneDocumentService(TaskDocumentService):
    kind='scene'
    filename='workflows.yaml'
    layout_filename='workflows.workflow.json'

    def __init__(self,scenes_root,tasks_root,config=None):
        super().__init__(scenes_root,config)
        self.library_root=tasks_root

    def _root(self,scene_id):
        root=(self.tasks_root/scene_id_to_relative_directory(scene_id)).resolve()
        if not root.is_relative_to(self.tasks_root):raise ValueError('Scene 路径越界')
        if not (root/'scene.yaml').is_file():raise FileNotFoundError('请先在工作流编辑器创建 Scene')
        if not (root/'scene.yaml').resolve().is_relative_to(root):raise ValueError('Scene 清单路径越界')
        raw=strict_load((root/'scene.yaml').read_text(encoding='utf-8'))
        if raw.get('id')!=scene_id:raise ValueError('Scene ID 与目录不一致')
        return root

    def list_scenes(self):
        sig=self._library_sig()
        with self._write_lock:
            hit=self._list_cache.get("scenes")
            if hit is not None and hit[0]==sig:
                return hit[1]
        result=self._list_scenes_uncached()
        with self._write_lock:
            self._list_cache["scenes"]=(sig,result)
        return result

    def _list_scenes_uncached(self):
        result=[]
        for path in sorted(scene_manifest_paths(self.tasks_root)):
            canonical='scene.'+'.'.join(path.parent.relative_to(self.tasks_root).parts)
            try:
                if not path.resolve().is_relative_to(self.tasks_root):raise ValueError('Scene 清单路径越界')
                raw=strict_load(path.read_text(encoding='utf-8')) or {}
                if not isinstance(raw,dict):raise ValueError('Scene 清单必须为映射')
                if raw.get('id')!=canonical:raise ValueError('Scene ID 与目录不一致')
                root=self._root(canonical)
                workflows={}
                error=None
                if (root/self.filename).is_file():
                    try:workflows=self.load(raw['id']).raw.get('workflows',{})
                    except ValueError as exc:error=str(exc)
                route=workflows.get(raw.get('return_workflow'),{})
                draft=not raw.get('anchors') or (raw['id']!='scene.home' and (not raw.get('parent') or not route.get('steps')))
                result.append({**raw,'workflows':list(workflows),'draft':draft or bool(error),'error':error})
            except (ValueError,TypeError,OSError,yaml.YAMLError) as exc:
                result.append({'id':canonical,'name':canonical,'parent':None,'workflows':[],'draft':True,'error':str(exc)})
        by_id={s['id']:s for s in result}
        for scene in result:
            errors=[scene['error']] if scene['error'] else []
            visited=set();current=scene['id']
            while current:
                if current in visited:errors.append('父 Scene 关系成环');break
                if current not in by_id:errors.append('父 Scene 不存在：'+str(current));break
                visited.add(current);current=by_id[current].get('parent')
            if scene['id']=='scene.home' and (scene.get('parent') or scene.get('return_workflow')):errors.append('主页不能设置父 Scene 或返回流程')
            if errors:scene.update(error='；'.join(errors),draft=True)
        return result

    def create(self,scene_id,name=''):
        with self._write_lock:
            candidate=(self.tasks_root/scene_id_to_relative_directory(scene_id)).resolve()
            if not candidate.is_relative_to(self.tasks_root):raise ValueError('Scene 路径越界')
            created=False
            if not (candidate/'scene.yaml').exists():
                if not name.strip():raise ValueError('新建 Scene 必须填写名称')
                candidate.mkdir(parents=True,exist_ok=True)
                with (candidate/'scene.yaml').open('x',encoding='utf-8') as file:
                    yaml.safe_dump({'schema_version':2,'id':scene_id,'name':name.strip(),'parent':None,'anchors':[],'anchor_mode':'all'},file,allow_unicode=True,sort_keys=False)
                created=True
            root=self._root(scene_id)
            if (root/self.filename).exists():return self.load(scene_id)
            raw=strict_load((root/'scene.yaml').read_text(encoding='utf-8'))
            workflow=raw.get('return_workflow') or 'main'
            task={'schema_version':2,'id':scene_id.replace('.','-')+'-routes','name':name or raw['name']+'返回路线','screen':{'width':720,'height':1280},'variables':{},'templates':{},'workflows':{w:{'steps':[]} for w in {'main',workflow}}}
            TaskDefinitionLoader().load_raw(task,root,allow_static=False)
            try:
                with (root/self.filename).open('x',encoding='utf-8') as file:yaml.safe_dump(task,file,allow_unicode=True,sort_keys=False)
            except Exception:
                if created:(root/'scene.yaml').unlink(missing_ok=True)
                raise
            self._sig_cache.invalidate()
            return self.load(scene_id)

    def properties(self,scene_id):
        text=(self._root(scene_id)/'scene.yaml').read_text(encoding='utf-8')
        return {'revision':revision(text),'raw':strict_load(text)}

    def preview_properties(self,scene_id,source,raw):
        current=self.properties(scene_id)
        if current['revision']!=source:raise ConflictError('Scene 属性已修改，请重新加载')
        if not isinstance(raw,dict) or raw.get('id')!=scene_id:raise ValueError('Scene ID 不可修改')
        if set(raw)-{'schema_version','id','name','parent','anchors','anchor_mode','return_workflow'}:raise ValueError('未知 Scene 属性')
        if raw.get('schema_version')!=2 or not isinstance(raw.get('name'),str) or not raw['name'].strip():raise ValueError('Scene 名称或版本无效')
        guard=getattr(self,'properties_guard',None)
        if guard:guard(scene_id,current['raw'],raw)
        root=self._root(scene_id)
        parent=raw.get('parent') or None
        route=raw.get('return_workflow') or None
        if scene_id=='scene.home' and (parent or route):raise ValueError('主页不能配置父 Scene 或返回工作流')
        parents={s['id']:s.get('parent') for s in self.list_scenes()}
        if parent and parent not in parents:raise ValueError('父 Scene 不存在')
        parents[scene_id]=parent
        for start in parents:
            seen=set();item=start
            while item:
                if item in seen:raise ValueError('Scene 父关系成环')
                if len(seen)>=16:raise ValueError('Scene 层级超过16')
                seen.add(item);item=parents.get(item)
        if route and route not in self.load(scene_id).raw['workflows']:raise ValueError('返回工作流不存在')
        anchors=raw.get('anchors',[]);anchor_mode=str(raw.get('anchor_mode','all')).lower()
        if anchor_mode not in {'all','any'}:raise ValueError('anchor_mode 必须为 all 或 any')
        if not isinstance(anchors,list):raise ValueError('anchors 必须为列表')
        from ..geometry import PixelRegion
        files=set()
        for anchor in anchors:
            if not isinstance(anchor,dict) or set(anchor)-{'file','threshold','region','ocr','condition'} or bool(anchor.get('file'))==bool(anchor.get('ocr')):raise ValueError('锚点必须配置 file 或 ocr 其中一种')
            if anchor.get('ocr'):
                recipe=(root/'ocr'/f"{anchor['ocr']}.yaml")
                if not recipe.is_file():raise ValueError(f"OCR 配方不存在: {anchor['ocr']}")
                continue
            path=(root/str(anchor.get('file',''))).resolve()
            if not path.is_relative_to(root) or not path.is_file() or path.suffix.lower()!='.png':raise ValueError('锚点图片不存在或路径越界')
            if any((folder/'scene.yaml').exists() for folder in path.parents if folder!=root and folder.is_relative_to(root)):raise ValueError('不能引用子 Scene 的素材')
            if path in files:raise ValueError('锚点重复')
            files.add(path)
            if not 0<float(anchor.get('threshold',.86))<=1:raise ValueError('锚点阈值须在 (0,1]')
            if anchor.get('region'):PixelRegion(**anchor['region']).validate(720,1280)
        proposed={**raw,'name':raw['name'].strip(),'parent':parent,'anchors':anchors,'anchor_mode':anchor_mode}
        if route:proposed['return_workflow']=route
        else:proposed.pop('return_workflow',None)
        return {'revision':source,'raw':proposed,'yaml_text':yaml.safe_dump(proposed,allow_unicode=True,sort_keys=False)}

    def save_properties(self,scene_id,source,raw):
        with self._write_lock:
            proposed=self.preview_properties(scene_id,source,raw)
            path=self._root(scene_id)/'scene.yaml'
            old=path.read_bytes()
            backup=path.parent/'.history'/('scene-'+secrets.token_hex(8));backup.mkdir(parents=True)
            (backup/'scene.yaml').write_bytes(old)
            temporary=path.with_name('.scene-'+secrets.token_hex(8)+'.tmp')
            try:
                temporary.write_text(proposed['yaml_text'],encoding='utf-8')
                if revision(path.read_text(encoding='utf-8'))!=source:raise ConflictError('Scene 属性已修改')
                os.replace(temporary,path)
            finally:temporary.unlink(missing_ok=True)
            self._sig_cache.invalidate()
            return self.properties(scene_id)

    def _validate(self,root,yaml_text):
        raw=strict_load(yaml_text)
        current=strict_load((root/self.filename).read_text(encoding='utf-8'))
        if not isinstance(raw,dict) or raw.get('id')!=current.get('id'):raise TaskValidationError(['Scene 返回流程 ID 不可更改'])
        task=TaskDefinitionLoader().load_raw(raw,root,allow_static=False)
        self._workflow_library({('scene',current['id']):task,task.id:task}).validate(task)
        manifest=strict_load((root/'scene.yaml').read_text(encoding='utf-8'))
        route=manifest.get('return_workflow')
        if route and route not in task.workflows:raise TaskValidationError([f'Scene 仍引用返回流程 {route}'])

    def validate_routes(self):
        catalog=SceneLoader().load(self.tasks_root)
        if 'scene.home' not in catalog.scenes:raise ValueError('缺少主页识别')
        for scene in catalog.scenes.values():
            if scene.id=='scene.home':
                if scene.parent or scene.return_workflow:raise ValueError('主页不能返回自身或其他场景')
            elif not scene.parent or not scene.route_task or scene.return_workflow not in scene.route_task.workflows:
                raise ValueError(f'{scene.id}: 草稿缺少父场景或返回工作流')
            elif not scene.route_task.workflows[scene.return_workflow].steps:raise ValueError(f'{scene.id}: 返回流程尚为空草稿')
            elif 'scene.home' not in catalog.ancestors(scene.id):raise ValueError(f'{scene.id}: 返回路径未到主页')
        return {'valid':True,'message':'结构校验通过；实际到达父场景仍需运行识别验证'}
