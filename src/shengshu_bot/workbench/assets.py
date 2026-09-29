"""Owner-scoped assets and semantic references shared by every workbench writer."""
import ast
import base64
import copy
import hashlib
import json
import os
import re
import secrets
from pathlib import Path

import cv2
import numpy as np
import yaml
from ..yaml_validation import strict_load

from .documents import ConflictError


def nodes(raw):
    def visit(steps, workflow):
        for node in steps or []:
            yield workflow, node
            for branch in ('then', 'else', 'body'):
                yield from visit(node.get(branch, []), workflow)
    for workflow, value in raw.get('workflows', {}).items():
        yield from visit(value.get('steps', []), workflow)


def template_uses(raw, template, replacement=None):
    """Only change template operands; never replace arbitrary user strings."""
    found=[]
    for workflow,node in nodes(raw):
        def record(field, uncertain=False):
            found.append({'workflow':workflow,'node_id':node['id'],'field':field,'kind':'node','uncertain':uncertain})
        if node.get('target',{}).get('template')==template:
            record('target.template')
            if replacement is not None:node['target']['template']=replacement
        expressions=[]
        for key in ('condition','input'):
            if key in node:expressions.append((node,key,key))
        if node.get('type')=='set':expressions.append((node,'value','value'))
        for key in ('inputs',):
            for field in node.get(key,{}) or {}:expressions.append((node[key],field,key+'.'+field))
        value=node.get('value')
        if node.get('type')=='return' and isinstance(value,dict):
            for field in value.get('outputs',{}) or {}:expressions.append((value['outputs'],field,'value.outputs.'+field))
            if 'retry_after_seconds' in value:expressions.append((value,'retry_after_seconds','value.retry_after_seconds'))
        for container,key,field in expressions:
            text=container.get(key)
            if not isinstance(text,str):continue
            try:tree=ast.parse(text,mode='eval')
            except SyntaxError:
                if re.search(r'\b(matches|count)\s*\(',text):record(field,True)
                continue
            edits=[]
            for call in ast.walk(tree):
                if not isinstance(call,ast.Call) or not isinstance(call.func,ast.Name) or call.func.id not in {'matches','count'}:continue
                if len(call.args)!=1 or not isinstance(call.args[0],ast.Constant) or not isinstance(call.args[0].value,str):
                    record(field,True);continue
                argument=call.args[0]
                if argument.value!=template:continue
                record(field)
                if replacement is not None:
                    lines=text.encode('utf-8').splitlines(keepends=True)
                    start=sum(map(len,lines[:argument.lineno-1]))+argument.col_offset
                    end=sum(map(len,lines[:argument.end_lineno-1]))+argument.end_col_offset
                    edits.append((start,end,json.dumps(replacement).encode()))
            if edits:
                data=text.encode('utf-8')
                for start,end,value in sorted(edits,reverse=True):data=data[:start]+value+data[end:]
                container[key]=data.decode('utf-8')
        if node.get('type')=='call':record('inputs',True)
    return found


class AssetService:
    def __init__(self,tasks,scenes,config,busy=lambda *_:False,popups=None):
        self.tasks,self.scenes,self.popups,self.config,self.busy=tasks,scenes,popups,config,busy
        self.lock=tasks._write_lock

    def owner(self,kind,id):
        if kind not in ('task','scene','popup'):raise ValueError('未知文档类型')
        service={'task':self.tasks,'scene':self.scenes,'popup':self.popups}.get(kind)
        if service is None:raise ValueError('弹窗文档服务不可用')
        root=service._root(id)
        if not (root/service.filename).is_file():raise ValueError('请先在编辑器创建所属文档')
        return service,root

    def path(self,kind,id,file):
        if not isinstance(file,str) or not file:raise ValueError('素材文件名无效')
        _,root=self.owner(kind,id);path=(root/file).resolve()
        if not path.is_relative_to(root) or path==root or '.history' in path.relative_to(root).parts:raise ValueError('素材路径越界')
        if path.suffix.lower()!='.png' and not (path.suffix=='.yaml' and path.parent in (root/'ocr',root/'swipes')):raise ValueError('只允许维护 PNG、OCR 或滑动素材，不能操作文档文件')
        if kind=='scene' and any((p/'scene.yaml').exists() for p in path.parents if p!=root and p.is_relative_to(root)):raise ValueError('素材属于其他 Scene')
        return path

    def metadata(self,root):
        path=root/'assets.metadata.json'
        if not path.resolve().is_relative_to(root):raise ValueError('素材元数据路径越界')
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}

    def fingerprint(self):
        # ponytail: scan local resources under one lock; index revisions if libraries grow large.
        digest=hashlib.sha256()
        for root in (self.config.tasks_path,self.config.scenes_path,self.config.interrupts_path):
            for path in sorted(root.rglob('*')) if root.exists() else []:
                if not path.is_file() or '.history' in path.parts or path.suffix not in ('.yaml','.json','.png'):continue
                if not path.resolve().is_relative_to(root.resolve()):raise ValueError('资源路径越界')
                digest.update(str(path).encode());digest.update(path.read_bytes())
        return digest.hexdigest()

    def references(self,kind,id,file):
        service,root=self.owner(kind,id);path=self.path(kind,id,file)
        doc=service.load(id);refs=[]
        for name,spec in doc.raw.get('templates',{}).items():
            if (root/spec['file']).resolve()==path:
                refs.extend({**ref,'template_id':name} for ref in template_uses(doc.raw,name))
        for workflow,node in nodes(doc.raw):
            source=doc.layout.get('nodes',{}).get(node['id'],{}).get('ocr_recipe')
            if source and file==f'ocr/{source}.yaml':refs.append({'kind':'node','workflow':workflow,'node_id':node['id'],'field':'ocr_recipe'})
            swipe=doc.layout.get('nodes',{}).get(node['id'],{}).get('swipe_source')
            if swipe and swipe.get('file')==file:refs.append({'kind':'node','workflow':workflow,'node_id':node['id'],'field':'swipe_source','association':'editor-only'})
        for preset in (root/'swipes').glob('*.yaml'):
            value=strict_load(preset.read_text(encoding='utf-8')) or {}
            if value.get('background')==file:
                refs.append({'kind':'swipe-background','field':'background','preset':preset.relative_to(root).as_posix()})
        if kind in {'scene','popup'}:
            for anchor in service.properties(id)['raw'].get('anchors',[]):
                file_ref=anchor.get('file') if isinstance(anchor,dict) else None
                if file_ref and (root/file_ref).resolve()==path:refs.append({'kind':kind+'-anchor','field':'anchors',kind+'_id':id})
                ocr_ref=anchor.get('ocr') if isinstance(anchor,dict) else None
                if ocr_ref and path==(root/'ocr'/f'{ocr_ref}.yaml').resolve():refs.append({'kind':kind+'-ocr-anchor','field':'anchors',kind+'_id':id})
        return [{**r,'document_kind':kind,'document_id':id} for r in refs]

    def list(self,kind,id):
        service,root=self.owner(kind,id);doc=service.load(id);meta=self.metadata(root);items=[]
        callers=self.callers(kind,id)
        for path in sorted(root.rglob('*')):
            if not path.is_file() or '.history' in path.parts:continue
            file=path.relative_to(root).as_posix()
            if path.suffix.lower()!='.png' and not (path.parent in (root/'ocr',root/'swipes') and path.suffix=='.yaml'):continue
            try:self.path(kind,id,file)
            except ValueError:continue
            templates=[{'id':key,**value} for key,value in doc.raw.get('templates',{}).items() if (root/value['file']).resolve()==path]
            recipe={}
            swipe=None
            if path.suffix=='.yaml':
                recipe_raw=strict_load(path.read_text(encoding='utf-8')) or {}
                if path.parent==root/'swipes':
                    from .swipes import validate_preset,preset_version
                    swipe={**validate_preset(recipe_raw),'version':preset_version(recipe_raw)}
                for _,node in nodes(recipe_raw):
                    if node.get('type')=='ocr':recipe['ocr']={k:v for k,v in node.items() if k in {'region','minimum_confidence','preprocess'}}
                    if node.get('type')=='regex':recipe['regex']={k:v for k,v in node.items() if k in {'pattern','groups'}}
                recipe['search_region']=recipe_raw.get('search_region')
            items.append({'file':file,'name':meta.get(file,{}).get('name',path.stem),'description':meta.get(file,{}).get('description',''),
                          'kind':'swipe' if swipe else meta.get(file,{}).get('kind','ocr-region' if path.suffix=='.yaml' else 'template'),
                          'metadata':meta.get(file,{}),'templates':templates,'references':self.references(kind,id,file),'callers':callers,'recipe':recipe,'swipe':swipe})
        return {'items':items,'revision':self.fingerprint()}

    def callers(self,kind,id):
        if kind!='task':return []
        edges=[]
        pairs=[(self.tasks,'task',self.tasks.list_tasks),(self.scenes,'scene',self.scenes.list_scenes)]
        if self.popups:pairs.append((self.popups,'popup',self.popups.list_popups))
        for service,owner_kind,listing in pairs:
            entries=listing()
            for entry in entries:
                try:raw=service.load(entry['id']).raw
                except (ValueError,FileNotFoundError):continue
                for workflow,node in nodes(raw):
                    if node.get('type')=='call-workflow' and node.get('task'):
                        edges.append({'kind':'node','document_kind':owner_kind,'document_id':entry['id'],'workflow':workflow,'node_id':node['id'],'field':'task','target':node['task']})
        targets={id};found=[]
        while True:
            next_edges=[e for e in edges if e not in found and e['target'] in targets]
            if not next_edges:return found
            found.extend(next_edges);targets.update(e['document_id'] for e in next_edges if e['document_kind']=='task')

    def assert_mutable(self,kind,id,file):
        if self.busy(kind,id,file):raise ConflictError('活动运行持有该素材，请先安全停止')
        refs=self.references(kind,id,file)
        if refs:raise ValueError('素材已被引用，不能修改识别行为或删除；请另存后替换：'+json.dumps(refs,ensure_ascii=False))

    def guard_document(self,kind,id,old,new):
        before=old.get('templates',{});after=new.get('templates',{})
        if self.busy(kind,id) and before!=after:raise ConflictError('活动运行持有该文档，不能修改模板配置')
        for name,spec in before.items():
            if after.get(name)==spec:continue
            if after.get(name,{}).get('file')==spec.get('file'):continue
            self.assert_mutable(kind,id,spec['file'])

    def guard_scene(self,id,old,new):
        if {k:v for k,v in old.items() if k!='name'}!={k:v for k,v in new.items() if k!='name'} and self.busy('scene',id):
            raise ConflictError('活动运行持有该 Scene，不能修改识别或返回配置')

    def guard_popup(self,id,old,new):
        if old!=new and self.busy('popup',id):raise ConflictError('活动运行持有该弹窗，不能修改识别或处理配置')

    def validate(self,raw,root,updates):
        from ..workflow import TaskDefinitionLoader
        from ..workflow.library import WorkflowLibrary
        task=TaskDefinitionLoader().load_raw(raw,root,pending_files=frozenset(p.resolve() for p in updates))
        WorkflowLibrary.from_config(self.config).validate(task)

    def preview(self,kind,id,request):
        service,root=self.owner(kind,id);file=request['file'];path=self.path(kind,id,file)
        if not path.is_file():raise FileNotFoundError(file)
        if path.parent==root/'swipes' and path.suffix=='.yaml':
            from .swipes import asset_operation
            return asset_operation(self,kind,id,request)
        doc=service.load(id);raw=copy.deepcopy(doc.raw);meta=self.metadata(root)
        refs=self.references(kind,id,file);operation=request['operation'];updates={};deletes=[]
        if operation=='template-geometry' and path.suffix.lower()=='.png':
            if self.busy(kind,id,file):raise ConflictError('活动运行持有该素材，请先安全停止')
            target_type=request.get('target_type');threshold=request.get('threshold')
            if target_type not in {'workflow-template','anchor'}:raise ValueError('未知模板目标类型')
            if not isinstance(threshold,(int,float)) or not 0<float(threshold)<=1:raise ValueError('阈值必须在 (0,1]')
            region=request.get('region')
            if region is not None:
                from ..geometry import PixelRegion
                if not isinstance(region,dict) or set(region)!={'x','y','width','height'}:raise ValueError('搜索区域格式无效')
                PixelRegion(**region).validate(self.config.width,self.config.height)
            rect=request.get('template_rect')
            previous_image='data:image/png;base64,'+base64.b64encode(path.read_bytes()).decode()
            proposed_image=None
            if rect is not None:
                from ..collector import validate_rect
                if not isinstance(rect,list) or len(rect)!=4 or any(type(value) is not int for value in rect):raise ValueError('模板区域必须为四个整数')
                validate_rect(tuple(rect),self.config.width,self.config.height,'模板区域')
                if region is not None:
                    x1,y1,x2,y2=rect
                    if not (region['x']<=x1<x2<=region['x']+region['width'] and region['y']<=y1<y2<=region['y']+region['height']):raise ValueError('搜索区域必须完整包含模板区域')
                source=request.get('screen_image')
                if not isinstance(source,str) or ',' not in source:raise ValueError('重新框选模板必须提供原始截图')
                try:data=base64.b64decode(source.split(',',1)[1],validate=True)
                except Exception as exc:raise ValueError('截图编码无效') from exc
                screen=cv2.imdecode(np.frombuffer(data,np.uint8),cv2.IMREAD_COLOR)
                if screen is None or screen.shape[:2]!=(self.config.height,self.config.width):raise ValueError(f'截图必须为 {self.config.width}x{self.config.height}')
                x1,y1,x2,y2=rect;ok,encoded=cv2.imencode('.png',screen[y1:y2,x1:x2])
                if not ok:raise OSError('模板图片编码失败')
                updates[path]=encoded.tobytes();proposed_image='data:image/png;base64,'+base64.b64encode(updates[path]).decode()
            if target_type=='workflow-template':
                template_id=str(request.get('template_id',''))
                item=raw.get('templates',{}).get(template_id)
                if not item or (root/item.get('file','')).resolve()!=path:raise ValueError('模板 ID 与素材文件不匹配')
                before_region=copy.deepcopy(item.get('region'))
                item['threshold']=float(threshold)
                if region is None:item.pop('region',None)
                else:item['region']=region
                affected=[name for name,value in raw.get('templates',{}).items() if (root/value.get('file','')).resolve()==path]
            else:
                if kind=='task':raise ValueError('普通任务没有识别锚点')
                properties=service.properties(id);property_raw=copy.deepcopy(properties['raw'])
                anchor=next((value for value in property_raw.get('anchors',[]) if (root/value.get('file','')).resolve()==path),None)
                if anchor is None:raise ValueError('锚点与素材文件不匹配')
                before_region=copy.deepcopy(anchor.get('region'))
                anchor['threshold']=float(threshold)
                if region is None:anchor.pop('region',None)
                else:anchor['region']=region
                proposed=service.preview_properties(id,properties['revision'],property_raw)
                property_name='scene.yaml' if kind=='scene' else 'interrupt.yaml'
                updates[root/property_name]=proposed['yaml_text'].encode('utf-8');affected=[file]
            request['_geometry']={'previous_image':previous_image,'proposed_image':proposed_image,'before_region':before_region,'after_region':region,'affected_templates':affected}
        elif operation=='save-as':
            new=request.get('new_id','')
            if not re.fullmatch('[a-z0-9][a-z0-9-]*',new) or new in raw.get('templates',{}):raise ValueError('新标识无效或已登记')
            target=path.with_name(new+path.suffix)
            if target.exists():raise ValueError('新文件已存在')
            data=path.read_bytes()
            if path.suffix=='.yaml':
                recipe=strict_load(data);recipe['id']=new
                data=yaml.safe_dump(recipe,allow_unicode=True,sort_keys=False).encode()
            else:
                old=next((v for v in raw.get('templates',{}).values() if (root/v['file']).resolve()==path),None)
                raw.setdefault('templates',{})[new]={**(old or {'threshold':.86}),'file':target.relative_to(root).as_posix()}
            updates[target]=data
            meta[target.relative_to(root).as_posix()]={**meta.get(file,{}),'name':request.get('name') or new}
        elif operation=='metadata':
            name=request.get('name','').strip();description=request.get('description','')
            if not name or len(name)>120 or not isinstance(description,str) or len(description)>2000:raise ValueError('素材名称或说明无效')
            meta[file]={**meta.get(file,{}),'name':name,'description':description}
        elif operation=='rename':
            if self.busy(kind,id,file):raise ConflictError('活动运行持有该素材，不能改名')
            old=request['template_id'];new=request['new_id']
            if not re.fullmatch('[a-z0-9][a-z0-9-]*',new) or new in raw.get('templates',{}):raise ValueError('模板 ID 无效或重复')
            if old not in raw.get('templates',{}) or (root/raw['templates'][old]['file']).resolve()!=path:raise ValueError('模板归属不匹配')
            uses=template_uses(raw,old,new)
            if any(r.get('uncertain') for r in uses):raise ValueError('存在动态表达式或无法确定的扩展引用，不能安全改名')
            raw['templates'][new]=raw['templates'].pop(old)
        elif operation=='register':
            self.assert_mutable(kind,id,file)
            new=request.get('new_id','')
            if path.suffix.lower()!='.png' or not re.fullmatch('[a-z0-9][a-z0-9-]*',new) or new in raw.get('templates',{}):raise ValueError('模板 ID 重复或素材不是 PNG')
            spec=meta.get(file,{})
            raw.setdefault('templates',{})[new]={'file':file,'threshold':spec.get('threshold',.86),**{k:spec[k] for k in ('region','offset') if spec.get(k)}}
        elif operation=='ocr-parameters' and path.suffix=='.yaml':
            if self.busy(kind,id,file):raise ConflictError('活动运行持有该素材，请先安全停止')
            spec=request.get('parameters',{})
            if not isinstance(spec,dict) or set(spec)-{'ocr','regex','search_region'}:raise ValueError('只允许修改 OCR、Regex 配方参数与搜索区域')
            recipe=strict_load(path.read_text(encoding='utf-8'))
            old_nodes={node.get('type'):copy.deepcopy(node) for _,node in nodes(recipe)}
            for _,node in nodes(recipe):
                kind_=node.get('type');allowed={'ocr':{'region','preprocess','minimum_confidence'},'regex':{'pattern'}}.get(kind_,set())
                if kind_ in spec:
                    if not isinstance(spec[kind_],dict) or set(spec[kind_])-allowed:raise ValueError('不允许修改配方标识或变量绑定')
                    node.update(spec[kind_])
            if 'search_region' in spec:
                sr=spec['search_region']
                if sr is None:
                    recipe.pop('search_region',None)
                else:
                    if not isinstance(sr,dict) or set(sr)-{'x','y','width','height'}:raise ValueError('搜索区域必须是 x/y/width/height')
                    recipe['search_region']={k:int(sr[k]) for k in ('x','y','width','height')}
            linked=set(request.get('overwrite_nodes') or [])
            conflicts=[]
            for workflow,node in nodes(raw):
                layout_node=doc.layout.get('nodes',{}).get(node.get('id'),{})
                if layout_node.get('ocr_recipe')!=path.stem:continue
                key=f'{workflow}/{node["id"]}'
                if node.get('type')=='ocr' and 'ocr' in spec:
                    changed=any(node.get(field)!=old_nodes.get('ocr',{}).get(field) for field in spec['ocr'])
                    if changed and key not in linked:conflicts.append({'node':key,'reason':'OCR 节点存在自定义参数'});continue
                    node.update(spec['ocr'])
                if node.get('type')=='ocr' and 'regex' in spec:
                    steps=raw.get('workflows',{}).get(workflow,{}).get('steps',[])
                    index=next((i for i,item in enumerate(steps) if item.get('id')==node.get('id')),None)
                    sibling=steps[index+1] if index is not None and index+1<len(steps) else None
                    if sibling and sibling.get('type')=='regex' and 'pattern' in spec['regex']:
                        regex_key=f'{workflow}/{sibling["id"]}';old_pattern=old_nodes.get('regex',{}).get('pattern')
                        if sibling.get('pattern')!=old_pattern and regex_key not in linked:conflicts.append({'node':regex_key,'reason':'Regex 节点存在自定义模式'});continue
                        sibling['pattern']=spec['regex']['pattern']
            updates[path]=yaml.safe_dump(recipe,allow_unicode=True,sort_keys=False).encode()
            if conflicts:request['_ocr_conflicts']=conflicts
            self.validate(raw,root,updates)
        elif operation=='parameters' and path.suffix=='.yaml':
            self.assert_mutable(kind,id,file)
            spec=request.get('parameters',{})
            if not isinstance(spec,dict) or set(spec)-{'ocr','regex'}:raise ValueError('只允许修改 OCR 和 Regex 配方参数')
            recipe=strict_load(path.read_text(encoding='utf-8'))
            for _,node in nodes(recipe):
                kind_=node.get('type');allowed={'ocr':{'region','preprocess','minimum_confidence'},'regex':{'pattern','groups'}}.get(kind_,set())
                if kind_ in spec:
                    if not isinstance(spec[kind_],dict) or set(spec[kind_])-allowed:raise ValueError('不允许修改配方标识或变量绑定')
                    node.update(spec[kind_])
            self.validate(recipe,root,{})
            updates[path]=yaml.safe_dump(recipe,allow_unicode=True,sort_keys=False).encode()
        elif operation in ('delete','unregister','parameters'):
            if operation!='parameters':self.assert_mutable(kind,id,file)
            elif self.busy(kind,id,file):raise ConflictError('活动运行持有该素材，请先安全停止')
            names=[key for key,value in raw.get('templates',{}).items() if (root/value['file']).resolve()==path]
            if operation in ('delete','unregister'):
                for name in names:del raw['templates'][name]
                if operation=='delete':deletes.append(path);meta.pop(file,None)
            else:
                spec=request.get('parameters',{})
                if set(spec)-{'threshold','region','offset'}:raise ValueError('不允许的素材参数')
                if 'threshold' in spec and (not isinstance(spec['threshold'],(int,float)) or not 0<spec['threshold']<=1):raise ValueError('阈值必须在 (0,1]')
                if spec.get('region'):
                    from ..geometry import PixelRegion
                    PixelRegion(**spec['region']).validate(720,1280)
                if 'offset' in spec and (not isinstance(spec['offset'],dict) or set(spec['offset'])!={'x','y'} or any(type(v)!=int for v in spec['offset'].values())):raise ValueError('点击偏移必须是 x/y 整数')
                for name in names:raw['templates'][name].update(spec)
                if not names:meta[file]={**meta.get(file,{}),**spec}
        else:raise ValueError('未知素材操作')
        if raw!=doc.raw and not (operation=='template-geometry' and request.get('target_type')=='anchor'):
            self.validate(raw,root,updates)
        if raw!=doc.raw:
            from .documents import preserve_comments
            updates[root/service.filename]=preserve_comments(doc.yaml_text,yaml.safe_dump(raw,allow_unicode=True,sort_keys=False)).encode('utf-8')
        if meta!=self.metadata(root):updates[root/'assets.metadata.json']=json.dumps(meta,ensure_ascii=False,indent=2).encode('utf-8')
        import difflib
        diff=''.join(''.join(difflib.unified_diff((p.read_text(encoding='utf-8') if p.exists() else '').splitlines(True),v.decode().splitlines(True),fromfile=str(p.relative_to(root)),tofile=str(p.relative_to(root)))) for p,v in updates.items() if p.suffix in ('.yaml','.json'))
        return {'revision':self.fingerprint(),'references':refs,'conflicts':request.pop('_ocr_conflicts',[]),'geometry':request.pop('_geometry',None),'changes':[str(p.relative_to(root)) for p in [*updates,*deletes]],'diff':diff,'raw':raw},updates,deletes

    def commit(self,kind,id,request,source):
        with self.lock:
            if self.fingerprint()!=source:raise ConflictError('素材或引用已变化，请重新预览')
            result,updates,deletes=self.preview(kind,id,request)
            self.write(kind,id,updates,deletes)
            return self.list(kind,id)

    def write(self,kind,id,updates,deletes=()):
        """Caller holds the shared lock and has validated every proposed write."""
        with self.lock:
            _,root=self.owner(kind,id)
            for path in [*updates,*deletes]:
                if not path.resolve().is_relative_to(root):raise ValueError('资源写入路径越界')
            backup=root/'.history'/('assets-'+secrets.token_hex(8))
            if not backup.resolve().is_relative_to(root):raise ValueError('备份路径越界')
            backup.mkdir(parents=True)
            previous={path:path.read_bytes() if path.exists() else None for path in [*updates,*deletes]}
            for i,(path,data) in enumerate(previous.items()):
                if data is not None:(backup/str(i)).write_bytes(data)
            (backup/'manifest.json').write_text(json.dumps([str(p.relative_to(root)) for p in previous]),encoding='utf-8')
            try:
                for path,data in updates.items():
                    path.parent.mkdir(parents=True,exist_ok=True)
                    temporary=path.with_name('.asset-'+secrets.token_hex(8)+'.tmp')
                    try:temporary.write_bytes(data);os.replace(temporary,path)
                    finally:temporary.unlink(missing_ok=True)
                for path in deletes:path.unlink()
                from ..workflow import TaskDefinitionLoader
                for path in updates:
                    if path.suffix=='.yaml':
                        if path.parent==root/'swipes':
                            from .swipes import validate_preset
                            validate_preset(strict_load(path.read_text(encoding='utf-8')))
                        elif path.name not in {'scene.yaml','interrupt.yaml'}:TaskDefinitionLoader().load_file(path)
            except Exception:
                for path,data in previous.items():
                    if data is None:path.unlink(missing_ok=True)
                    else:path.write_bytes(data)
                raise
