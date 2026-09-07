from __future__ import annotations

import asyncio
import base64
import json
import hashlib
import os
import re
import secrets
import threading
import time
import webbrowser
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

import cv2
import yaml
from ..yaml_validation import strict_load
from ..scenes.loader import scene_manifest_paths

from .documents import ConflictError, TaskDocumentService
from .security import DeviceLease, local_origin
from ..workflow import NodeTypeRegistry, TaskDefinitionLoader, TaskValidationError


def _document(value):
    data=asdict(value)
    return data


def create_app(config, *, token: str | None = None, context_factory=None, device=None, initial: dict[str, Any] | None = None, swipe_source_factory=None):
    try:
        from fastapi import FastAPI, Header, HTTPException, Request, WebSocket
        from fastapi.responses import FileResponse
        from fastapi.staticfiles import StaticFiles
        globals()["Request"], globals()["WebSocket"] = Request, WebSocket
    except ImportError as exc:
        raise RuntimeError("工作台依赖未安装，请执行 uv sync --extra workbench") from exc

    session_token=token or secrets.token_urlsafe(32)
    service=TaskDocumentService(config.tasks_path,config)
    from .scene_documents import SceneDocumentService
    scene_service=SceneDocumentService(config.scenes_path,config.tasks_path)
    scene_service._write_lock=service._write_lock
    from .popup_documents import PopupDocumentService
    popup_service=PopupDocumentService(config.interrupts_path,config.tasks_path)
    popup_service._write_lock=service._write_lock
    from .automation_documents import AutomationDocumentService
    automation_service=AutomationDocumentService(config)
    automation_service.lock=service._write_lock
    from .interrupt_documents import InterruptDocumentService
    interrupt_services={}
    def interrupt_service(popup_id):
        if popup_id not in interrupt_services:
            interrupt_services[popup_id]=InterruptDocumentService(config,popup_id)
            interrupt_services[popup_id].lock=service._write_lock
            interrupt_services[popup_id].mutation_guard=lambda old,new:guard_interrupt(popup_id,old,new)
        return interrupt_services[popup_id]
    lease=DeviceLease()
    from .runs import RunManager
    runs = RunManager(config.tasks_path, context_factory, lease,config) if context_factory is not None else None
    from .daemon import DaemonManager
    daemon = DaemonManager(config, context_factory, lease, runs.sink) if runs is not None else None
    from .assets import AssetService
    def resource_busy(kind,id,file=None):
        documents={'task':service,'scene':scene_service,'popup':popup_service}[kind]
        root=documents._root(id)
        path=(root/file).resolve() if file else None
        contexts=[]
        if runs:
            for session in runs.sessions.values():
                if session.thread and session.thread.is_alive():
                    if session.task_id==id and (file is None or session.context is None):return True
                    if session.context:contexts.append(session.context)
        if daemon and daemon._thread and daemon._thread.is_alive():contexts.append(daemon._context)
        for context in contexts:
            library=getattr(context,'workflow_library',None)
            if library and any(t.root==root and (path is None or any(s.file==path for s in t.templates.values())) for t in library.tasks.values()):return True
            matcher=getattr(context,'scene_matcher',None)
            catalog=getattr(matcher,'loaded_catalog',None)
            if kind=='scene' and catalog and id in catalog.scenes:
                scene=catalog.scenes[id]
                if path is None or any(a.file==path for a in scene.anchors) or (scene.route_task and any(s.file==path for s in scene.route_task.templates.values())):return True
        return False
    asset_service=AssetService(service,scene_service,config,resource_busy,popup_service)
    from .document_trash import DocumentTrashService
    def document_busy(kind,id):
        try:return resource_busy(kind,id)
        except (ValueError,FileNotFoundError):
            return bool(runs and any(s.thread and s.thread.is_alive() and s.task_id==id for s in runs.sessions.values()))
    document_trash=DocumentTrashService(service,scene_service,popup_service,config,document_busy)
    from .swipes import SwipeTests, capture_preset
    swipe_tests=SwipeTests(device,lease,asset_service,swipe_source_factory)
    swipe_previews={}
    swipe_captures={}
    def guard_interrupt(popup_id,old,new):
        if old.get('detection')!=new.get('detection') and old.get('detection',{}).get('file')==new.get('detection',{}).get('file') and (config.interrupts_path/popup_id/'interrupt.yaml').exists():
            raise ValueError('已绑定弹窗入口不允许原地修改识别参数；请上传新素材再绑定')
        active=(runs and any(s.thread and s.thread.is_alive() for s in runs.sessions.values())) or (daemon and daemon._thread and daemon._thread.is_alive())
        if active and old!=new:raise ConflictError('活动会话期间不能修改弹窗定义')
    service.mutation_guard=lambda id,old,new:asset_service.guard_document('task',id,old,new)
    scene_service.mutation_guard=lambda id,old,new:asset_service.guard_document('scene',id,old,new)
    scene_service.properties_guard=asset_service.guard_scene
    popup_service.mutation_guard=lambda id,old,new:asset_service.guard_document('popup',id,old,new)
    popup_service.properties_guard=asset_service.guard_popup
    def guard_referenced_popup(popup_id):
        references=[]
        for profile_id,profile in (automation_service.load()['raw'].get('profiles') or {}).items():
            if popup_id in (profile or {}).get('enabled_interrupts',[]):references.append(str(profile_id))
            for entry in (*(profile or {}).get('routine',[]),*(profile or {}).get('scheduled',[])):
                if popup_id in (entry or {}).get('interrupts',[]):references.append(f'{profile_id}/{(entry or {}).get("task") or (entry or {}).get("id")}')
        if references:raise ValueError('弹窗已被执行方案引用，不能取消锚点或处理工作流：'+', '.join(references))
    popup_service.reference_guard=guard_referenced_popup
    @asynccontextmanager
    async def lifespan(_app):
        try:yield
        finally:
            swipe_tests.close()
            if runs:runs.close()
            if daemon:daemon.stop()

    app=FastAPI(title="圣树唤歌可视化工作台", docs_url=None, redoc_url=None, lifespan=lifespan)
    from fastapi.responses import JSONResponse
    @app.exception_handler(HTTPException)
    async def http_error(_request,exc):
        detail=exc.detail if isinstance(exc.detail,dict) else {"message":str(exc.detail)}
        return JSONResponse({"code":detail.get("code",f"http-{exc.status_code}"),"message":detail.get("message",str(exc.detail)),"errors":detail.get("errors",[])},status_code=exc.status_code,headers=exc.headers)
    @app.exception_handler(ValueError)
    @app.exception_handler(yaml.YAMLError)
    async def invalid_input(_request,exc):
        return JSONResponse({"code":"invalid-input","message":str(exc)},status_code=422)
    @app.exception_handler(ConflictError)
    async def document_conflict(_request,exc):
        return JSONResponse({'code':'revision-conflict','message':str(exc)},status_code=409)
    @app.exception_handler(KeyError)
    async def missing_input(_request,exc):
        return JSONResponse({"code":"missing-field","message":f"缺少字段或引用不存在: {exc}"},status_code=400)
    @app.exception_handler(FileNotFoundError)
    async def missing_file(_request,exc):
        return JSONResponse({"code":"not-found","message":str(exc)},status_code=404)
    app.state.token=session_token
    app.state.config=config
    app.state.documents=service
    app.state.capture_previews={}
    app.state.task_previews={}
    app.state.asset_previews={}
    app.state.document_previews={}
    app.state.assets=asset_service
    app.state.swipe_tests=swipe_tests
    app.state.device_previews={}
    app.state.capture_revisions={}
    app.state.initial=initial or {}
    from ..ocr import RapidOcrService
    ocr_service=RapidOcrService(config.ocr_config_path)
    ocr_lock=threading.Lock()

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.url.path.startswith("/api/"):
            supplied=request.headers.get("x-workbench-token") or request.query_params.get("token")
            if not secrets.compare_digest(supplied or "", session_token):
                from fastapi.responses import JSONResponse
                return JSONResponse({"code":"unauthorized","message":"工作台会话令牌无效"},status_code=401)
            origin=request.headers.get("origin")
            if not local_origin(origin, request.headers.get("host", "")):
                from fastapi.responses import JSONResponse
                return JSONResponse({"code":"origin-denied","message":"只允许本机工作台来源"},status_code=403)
            if request.method in {"POST","PUT"}:
                try:
                    content=await request.body()
                    if len(content)>16*1024*1024:return JSONResponse({"code":"too-large","message":"请求超过16MB限制"},status_code=413)
                    if not isinstance(json.loads(content or b"{}"),dict):raise ValueError
                except (ValueError,UnicodeError):return JSONResponse({"code":"invalid-json","message":"请求必须是JSON对象"},status_code=422)
        return await call_next(request)

    def failure(exc: Exception):
        if isinstance(exc, ConflictError): raise HTTPException(409,detail={"code":"conflict","message":str(exc)})
        if isinstance(exc, RuntimeError): raise HTTPException(409,detail={"code":"runtime-error","message":str(exc)})
        if isinstance(exc, TaskValidationError): raise HTTPException(422,detail={"code":"invalid-task","message":str(exc),"errors":exc.errors})
        if isinstance(exc, (ValueError, FileNotFoundError)): raise HTTPException(400,detail={"code":"bad-request","message":str(exc)})
        raise exc

    @app.get("/api/v1/bootstrap")
    def bootstrap():
        data=dict(app.state.initial);path=data.pop("image_path",None)
        if path:
            target=Path(path).expanduser().resolve()
            if not target.is_file():raise HTTPException(400,"初始采集图片不存在")
            screen=cv2.imdecode(__import__("numpy").fromfile(target,dtype=__import__("numpy").uint8),cv2.IMREAD_COLOR)
            if screen is None or tuple(screen.shape[1::-1])!=(config.width,config.height):raise HTTPException(400,"初始采集图片必须为720x1280")
            ok,encoded=cv2.imencode(".png",screen);data["image"]="data:image/png;base64,"+base64.b64encode(encoded).decode() if ok else None
        return data
    @app.get("/api/v1/environment")
    def environment():
        import sys
        return {"python":sys.version.split()[0],"opencv":cv2.__version__,"adb":config.adb_path,"serial":config.serial,"screen":{"width":config.width,"height":config.height},
                "package":config.package_name,"paths":{"tasks":str(config.tasks_path),"scenes":str(config.scenes_path),
                "logs":str(config.logs_path),"failures":str(config.failure_path)}}

    @app.post("/api/v1/environment/check")
    def environment_check():
        import contextlib, io
        from ..cli import _doctor
        data=environment()
        if device is None:return {**data,"ok":False,"checks":"未连接设备"}
        output=io.StringIO()
        try:
            with contextlib.redirect_stdout(output):code=_doctor(config,device)
            return {**data,"ok":code==0,"checks":output.getvalue()}
        except Exception as exc:return {**data,"ok":False,"checks":str(exc)}

    @app.get("/api/v1/environment/devices")
    def devices():
        import subprocess
        try:
            result=subprocess.run([config.adb_path,"devices"],capture_output=True,text=True,timeout=15,check=True)
            rows=[line.split() for line in result.stdout.splitlines()[1:] if line.strip()]
            return {"devices":[{"serial":row[0],"state":row[1]} for row in rows if len(row)>=2]}
        except (OSError,subprocess.SubprocessError) as exc:raise HTTPException(400,detail={"message":f"ADB 设备查询失败: {exc}"})

    @app.post("/api/v1/environment/preview")
    def device_preview(body:dict):
        serial=str(body.get("serial",""))
        if not any(item["serial"]==serial and item["state"]=="device" for item in devices()["devices"]):raise HTTPException(400,"设备不在线")
        token=secrets.token_urlsafe(24);app.state.device_previews={token:(time.monotonic(),config.serial,serial)}
        return {"preview_token":token,"changes":{"serial":{"before":config.serial,"after":serial}}}

    @app.post("/api/v1/environment/apply")
    def device_apply(body:dict):
        nonlocal config,context_factory,device
        from ..cli import _context
        from ..device import AdbDevice,SynchronizedDevice
        from ..runtime import RunMode
        item=app.state.device_previews.pop(str(body.get("preview_token","")),None)
        if not item or time.monotonic()-item[0]>600 or config.serial!=item[1]:raise HTTPException(409,"设备预览已失效")
        try:lease.acquire("device-switch")
        except RuntimeError as exc:return failure(exc)
        try:
            candidate=SynchronizedDevice(AdbDevice(item[2],config.adb_path))
            if not candidate.is_online() or candidate.display_size()!=(720,1280):raise ValueError("目标设备不在线或分辨率不是720×1280")
            device=candidate
            swipe_tests.device=candidate
            swipe_captures.clear()
            config=replace(config,serial=item[2]);app.state.config=config
            context_factory=lambda mode=RunMode.CONFIRM:_context(config,device,mode)
            if runs:runs.context_factory=context_factory
            if daemon:daemon.context_factory=context_factory;daemon.config=config
            return environment()
        except Exception as exc:return failure(exc)
        finally:lease.release("device-switch")

    @app.get("/api/v1/tasks")
    def tasks(): return service.list_tasks()

    @app.get("/api/v1/tasks/{task_id}")
    def task(task_id:str):
        try:return _document(service.load(task_id))
        except Exception as exc:return failure(exc)

    @app.post("/api/v1/tasks")
    async def create_task(request:Request):
        body=await request.json()
        try:return _document(service.create(str(body.get("id","")),str(body.get("name",""))))
        except Exception as exc:return failure(exc)

    @app.post("/api/v1/tasks/{task_id}/duplicate")
    async def duplicate(task_id:str,request:Request):
        body=await request.json()
        try:return _document(service.duplicate(task_id,str(body.get("id","")),str(body.get("name",""))))
        except Exception as exc:return failure(exc)

    @app.get("/api/v1/tasks/{task_id}/assets")
    @app.get("/api/v1/scenes/{task_id}/assets")
    @app.get("/api/v1/popups/{task_id}/assets")
    def assets(task_id:str,request:Request):
        try:
            documents=popup_service if '/popups/' in request.url.path else scene_service if '/scenes/' in request.url.path else service
            doc=documents.load(task_id);root=documents._root(task_id)
            prefix='scenes' if documents is scene_service else 'popups' if documents is popup_service else 'tasks'
            registered={str(item.get("file")) for item in (doc.raw.get("templates") or {}).values()}
            images=[]
            for path in root.rglob("*.png"):
                if not path.resolve().is_relative_to(root):continue
                if documents is scene_service and any((root/parent/'scene.yaml').exists() for parent in path.relative_to(root).parents if str(parent)!='.'):continue
                relative=path.relative_to(root).as_posix()
                images.append({"file":relative,"registered":relative in registered,"url":f"/api/v1/{prefix}/{task_id}/asset?file={relative}"})
            recipes=[]
            for path in root.glob("ocr/*.yaml"):
                recipe=strict_load(path.read_text(encoding="utf-8")) or {}
                steps=((recipe.get("workflows") or {}).get("main") or {}).get("steps") or []
                ocr=next((item for item in steps if item.get("type")=="ocr"),None)
                regex=next((item for item in steps if item.get("type")=="regex"),None)
                if isinstance(ocr,dict) and isinstance(regex,dict):
                    recipe_id=str(recipe.get("id") or path.stem)
                    regex_data={key:value for key,value in regex.items() if key not in {"id","type"}}
                    variables=dict(recipe.get("variables") or {})
                    groups=dict(regex_data.get("groups") or {})
                    try:names=re.compile(str(regex_data.get("pattern", ""))).groupindex
                    except re.error:names={}
                    prefix=recipe_id.replace("-", "_")
                    for name in names:
                        groups.setdefault(name,{"output":f"{prefix}_{name}_text","default":"0"})
                        variables.setdefault(f"{prefix}_{name}_text",{"type":"string","default":"0"})
                    regex_data["groups"]=groups
                    recipes.append({"id":recipe_id,"file":path.relative_to(root).as_posix(),"ocr":{key:value for key,value in ocr.items() if key not in {"id","type"}},"regex":regex_data,"variables":variables})
            return {"templates":doc.raw.get("templates") or {},"images":images,"ocr_recipes":recipes}
        except Exception as exc:return failure(exc)

    @app.get("/api/v1/tasks/{task_id}/asset")
    @app.get("/api/v1/scenes/{task_id}/asset")
    @app.get("/api/v1/popups/{task_id}/asset")
    def asset(task_id:str,file:str,request:Request):
        documents=popup_service if '/popups/' in request.url.path else scene_service if '/scenes/' in request.url.path else service
        root=documents._root(task_id);path=(root/file).resolve()
        try:path.relative_to(root)
        except ValueError:raise HTTPException(400,"素材路径越界")
        if not path.is_file() or path.suffix.lower()!=".png":raise HTTPException(404,"素材不存在")
        return FileResponse(path)

    @app.delete("/api/v1/tasks/{task_id}/assets")
    @app.delete("/api/v1/scenes/{task_id}/assets")
    @app.delete("/api/v1/popups/{task_id}/assets")
    async def delete_asset(task_id:str,request:Request):
        raise HTTPException(409,'删除素材必须先通过素材管理的影响预览并确认提交')
    @app.get("/api/v1/catalog/nodes")
    def nodes():return NodeTypeRegistry().public()

    @app.get("/api/v1/catalog/workflows")
    def workflows():return service.workflow_catalog()

    @app.get("/api/v1/scenes")
    def scene_documents():return scene_service.list_scenes()

    @app.get('/api/v1/popups')
    def popup_documents():return popup_service.list_popups()

    @app.get('/api/v1/documents')
    def document_catalog():
        return ([{**item,'kind':'task','draft':bool(item.get('invalid')),'can_copy':True} for item in service.list_tasks()]+
                [{**item,'kind':'scene','can_copy':False} for item in scene_service.list_scenes()]+
                [{**item,'kind':'popup','can_copy':False} for item in popup_service.list_popups()])

    @app.get('/api/v1/documents/trash')
    def document_trash_catalog():return document_trash.list()

    @app.post('/api/v1/documents/operations/preview')
    async def preview_document_operation(request:Request):
        body=await request.json()
        with service._write_lock:result=document_trash.preview(body)
        token=None
        if result['can_commit']:
            token=secrets.token_urlsafe(24)
            if len(app.state.document_previews)>=32:app.state.document_previews.pop(next(iter(app.state.document_previews)))
            app.state.document_previews[token]=(time.monotonic(),body,result)
        return {**result,'preview_token':token}

    @app.post('/api/v1/documents/operations/commit')
    async def commit_document_operation(request:Request):
        body=await request.json();item=app.state.document_previews.pop(str(body.get('preview_token','')),None)
        if body.get('confirmed') is not True or item is None or time.monotonic()-item[0]>600:
            raise ConflictError('文档操作预览不存在或已过期')
        with service._write_lock:
            current=document_trash.preview(item[1])
            if not current['can_commit'] or [(x.get('kind'),x.get('id'),x.get('trash_id'),x.get('fingerprint')) for x in current['items']]!=[(x.get('kind'),x.get('id'),x.get('trash_id'),x.get('fingerprint')) for x in item[2]['items']]:
                raise ConflictError('文档、回收站或引用在预览后已变化，请重新预览')
            result=document_trash.commit(current)
            if daemon and result['operation'] in {'delete','restore'}:daemon.refresh_interrupts()
            return result

    @app.get('/api/v1/assets/{kind}/{document_id}')
    def managed_assets(kind:str,document_id:str):return asset_service.list(kind,document_id)

    @app.post('/api/v1/assets/{kind}/{document_id}/preview')
    async def preview_asset(kind:str,document_id:str,request:Request):
        body=await request.json()
        with service._write_lock:result,_,_=asset_service.preview(kind,document_id,body)
        key=secrets.token_urlsafe(24)
        if len(app.state.asset_previews)>=32:app.state.asset_previews.pop(next(iter(app.state.asset_previews)))
        app.state.asset_previews[key]=(time.monotonic(),kind,document_id,body,result['revision'])
        return {**result,'preview_token':key}

    @app.post('/api/v1/assets/{kind}/{document_id}/commit')
    async def commit_asset(kind:str,document_id:str,request:Request):
        body=await request.json();item=app.state.asset_previews.pop(body.get('preview_token',''),None)
        if body.get('confirmed') is not True or not item or time.monotonic()-item[0]>600 or item[1:3]!=(kind,document_id):raise ConflictError('素材预览过期')
        return asset_service.commit(kind,document_id,item[3],item[4])

    @app.get('/api/v1/scenes/{scene_id}/properties')
    def scene_properties(scene_id:str):return scene_service.properties(scene_id)

    @app.post('/api/v1/scenes/{scene_id}/properties/preview')
    async def preview_scene_properties(scene_id:str,request:Request):
        body=await request.json()
        result=scene_service.preview_properties(scene_id,body.get('source_revision'),body.get('raw'))
        key=secrets.token_urlsafe(24)
        if len(app.state.task_previews)>=32:app.state.task_previews.pop(next(iter(app.state.task_previews)))
        app.state.task_previews[key]=(time.monotonic(),'scene-properties',scene_id,result['revision'],result['raw'],asset_service.fingerprint())
        return {**result,'preview_token':key}

    @app.put('/api/v1/scenes/{scene_id}/properties')
    async def save_scene_properties(scene_id:str,request:Request):
        body=await request.json();item=app.state.task_previews.pop(body.get('preview_token',''),None)
        if body.get('confirmed') is not True or not item or time.monotonic()-item[0]>600 or item[1:5]!=('scene-properties',scene_id,body.get('source_revision'),body.get('raw')):
            raise ConflictError('Scene 属性预览过期或内容变化')
        with service._write_lock:
            if asset_service.fingerprint()!=item[5]:raise ConflictError('Scene 素材或引用已变化，请重新预览')
            return scene_service.save_properties(scene_id,body['source_revision'],body['raw'])

    @app.post("/api/v1/scenes/validate-routes")
    def validate_scene_routes():return scene_service.validate_routes()

    @app.get("/api/v1/scenes/{scene_id}/document")
    def scene_document(scene_id:str):return _document(scene_service.load(scene_id))

    @app.post("/api/v1/scenes/{scene_id}/document")
    async def create_scene_document(scene_id:str,request:Request):
        body=await request.body();data=json.loads(body) if body else {}
        return _document(scene_service.create(scene_id,str(data.get('name',''))))

    @app.get('/api/v1/popups/{popup_id}/document')
    def popup_document(popup_id:str):return _document(popup_service.load(popup_id))

    @app.post('/api/v1/popups/{popup_id}/document')
    async def create_popup_document(popup_id:str,request:Request):
        body=await request.body();data=json.loads(body) if body else {}
        return _document(popup_service.create(popup_id,str(data.get('name',''))))

    @app.get('/api/v1/popups/{popup_id}/properties')
    def popup_properties(popup_id:str):return popup_service.properties(popup_id)

    @app.post('/api/v1/popups/{popup_id}/properties/preview')
    async def preview_popup_properties(popup_id:str,request:Request):
        body=await request.json();result=popup_service.preview_properties(popup_id,body.get('source_revision'),body.get('raw'))
        key=secrets.token_urlsafe(24);app.state.task_previews[key]=(time.monotonic(),'popup-properties',popup_id,result['revision'],result['raw'],asset_service.fingerprint())
        return {**result,'preview_token':key}

    @app.put('/api/v1/popups/{popup_id}/properties')
    async def save_popup_properties(popup_id:str,request:Request):
        body=await request.json();item=app.state.task_previews.pop(body.get('preview_token',''),None)
        if body.get('confirmed') is not True or not item or time.monotonic()-item[0]>600 or item[1:5]!=('popup-properties',popup_id,body.get('source_revision'),body.get('raw')):raise ConflictError('弹窗设置预览过期或内容变化')
        with service._write_lock:
            if asset_service.fingerprint()!=item[5]:raise ConflictError('弹窗素材或引用已变化，请重新预览')
            result=popup_service.save_properties(popup_id,body['source_revision'],body['raw'])
            if daemon:daemon.refresh_interrupts()
            return result

    @app.get("/api/v1/catalog/extensions")
    def extensions(task: str | None = None):
        from ..extensions import VisionFunctionRegistry
        return VisionFunctionRegistry().list(task)

    @app.get("/api/v1/catalog/scenes")
    def scenes():
        output=[]
        if config.scenes_path.exists():
            for path in scene_manifest_paths(config.scenes_path):
                try:
                    raw=strict_load(path.read_text(encoding="utf-8")) or {}
                    output.append({"id":raw.get("id"),"name":raw.get("name"),"parent":raw.get("parent")})
                except (OSError,yaml.YAMLError):pass
        return output

    @app.post('/api/v1/tasks/{task_id}/clipboard/{operation}')
    @app.post('/api/v1/scenes/{task_id}/document/clipboard/{operation}')
    @app.post('/api/v1/popups/{task_id}/document/clipboard/{operation}')
    async def clipboard(task_id: str, operation: str, request: Request):
        from .clipboard import fragment_export, fragment_preview
        documents = popup_service if '/popups/' in request.url.path else scene_service if '/scenes/' in request.url.path else service
        try:
            payload = await request.body()
            if len(payload) > 8 * 1024 * 1024: raise ValueError('剪贴板请求超过8 MiB')
            body = json.loads(payload)
            raw, layout = body['raw'], body.get('layout') or {}
            root = documents._root(task_id)
            source = {'document': task_id, 'kind': documents.kind, 'origin': str(request.base_url)}
            if operation == 'export':
                return fragment_export(raw, layout, body['workflow'], body['ids'], source)
            if operation != 'preview': raise ValueError('未知剪贴板操作')
            from ..extensions import VisionFunctionRegistry
            return fragment_preview(raw, layout, body['fragment'], body['workflow'], body.get('scope', []), body['index'], body.get('mappings') or {},
                                    source, root, getattr(documents, 'library_root', documents.tasks_root),
                                    [x['name'] for x in VisionFunctionRegistry().list(task_id)], [x['id'] for x in scenes()])
        except (ValueError, KeyError, TypeError, OSError, RecursionError, AttributeError, SyntaxError) as exc:
            return failure(ValueError(str(exc)))

    @app.post("/api/v1/tasks/{task_id}/scope-review")
    @app.post("/api/v1/scenes/{task_id}/document/scope-review")
    @app.post("/api/v1/popups/{task_id}/document/scope-review")
    async def review_scope(task_id:str,request:Request):
        documents=popup_service if '/popups/' in request.url.path else scene_service if '/scenes/' in request.url.path else service
        try:
            from ..workflow.scope_review import scope_review
            from ..workflow.library import WorkflowLibrary
            body=await request.json();raw=body.get('raw')
            if not isinstance(raw,dict) or not isinstance(raw.get('workflows'),dict):raise ValueError('需要工作流文档映射')
            root=documents._root(task_id)
            result=scope_review(raw)
            try:
                task=TaskDefinitionLoader().load_raw(raw,root,allow_static=documents.kind=='task')
                WorkflowLibrary(getattr(documents,'library_root',documents.tasks_root),{task.id:task}).validate(task)
                result['diagnostics']=[]
            except TaskValidationError as exc:result['diagnostics']=exc.errors
            return result
        except Exception as exc:return failure(exc)

    @app.post("/api/v1/tasks/{task_id}/validate")
    @app.post("/api/v1/scenes/{task_id}/document/validate")
    @app.post("/api/v1/popups/{task_id}/document/validate")
    async def validate(task_id:str,request:Request):
        documents=popup_service if '/popups/' in request.url.path else scene_service if '/scenes/' in request.url.path else service
        body=await request.json()
        try:
            preview=documents.preview(task_id,str(body.get("source_revision","")),str(body.get("yaml_text","")))
            return {"valid":True,"diff":preview.diff}
        except Exception as exc:return failure(exc)

    @app.post("/api/v1/tasks/{task_id}/preview")
    @app.post("/api/v1/scenes/{task_id}/document/preview")
    @app.post("/api/v1/popups/{task_id}/document/preview")
    async def preview(task_id:str,request:Request):
        documents=popup_service if '/popups/' in request.url.path else scene_service if '/scenes/' in request.url.path else service
        body=await request.json()
        try:
            result=documents.preview(task_id,str(body.get("source_revision","")),str(body.get("yaml_text","")))
            current=documents.load(task_id).raw
            proposed=strict_load(result.yaml_text)
            changes=[{"field":key,"before":current.get(key),"after":proposed.get(key)}
                     for key in sorted(set(current)|set(proposed)) if current.get(key)!=proposed.get(key)]
            token=secrets.token_urlsafe(24)
            if len(app.state.task_previews)>=32:app.state.task_previews.pop(next(iter(app.state.task_previews)))
            app.state.task_previews[token]=(time.monotonic(),task_id,result.revision,result.yaml_text,body.get("layout") or {})
            return {"valid":True,"diff":result.diff,"changes":changes,"preview_token":token,"yaml_text":result.yaml_text}
        except Exception as exc:return failure(exc)

    @app.put("/api/v1/tasks/{task_id}")
    @app.put("/api/v1/scenes/{task_id}/document")
    @app.put("/api/v1/popups/{task_id}/document")
    async def save(task_id:str,request:Request):
        documents=popup_service if '/popups/' in request.url.path else scene_service if '/scenes/' in request.url.path else service
        body=await request.json()
        if body.get("confirmed") is not True:raise HTTPException(400,detail={"code":"confirmation-required","message":"必须确认差异"})
        item=app.state.task_previews.pop(str(body.get("preview_token","")),None)
        expected=(task_id,str(body.get("source_revision","")),str(body.get("yaml_text","")),body.get("layout") or {})
        if item is None or time.monotonic()-item[0]>600 or item[1:]!=expected:
            raise HTTPException(409,detail={"code":"preview-expired","message":"保存内容与预览不一致或预览过期，请重新预览"})
        try:
            result=_document(documents.commit(task_id,str(body.get("source_revision","")),str(body.get("yaml_text","")),body.get("layout") or {}))
            if documents is popup_service and daemon:daemon.refresh_interrupts()
            return result
        except Exception as exc:return failure(exc)

    def capture_screen(body):
        if body.get("image"):
            raw=str(body["image"]).split(",",1)[-1]
            screen=cv2.imdecode(__import__("numpy").frombuffer(base64.b64decode(raw),dtype=__import__("numpy").uint8),cv2.IMREAD_COLOR)
        elif device is not None:
            screen=device.screenshot()
        else:raise ValueError("必须提供本地图片或连接 ADB 设备")
        if screen is None or tuple(screen.shape[1::-1])!=(config.width,config.height):raise ValueError("采集图片必须为 720x1280")
        return screen

    def image_url(screen):
        ok,encoded=cv2.imencode(".png",screen)
        if not ok:raise ValueError("图片编码失败")
        return "data:image/png;base64,"+base64.b64encode(encoded).decode()

    def file_revision(path):
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None

    def remember_capture(token,paths):
        if len(app.state.capture_previews)>32:
            oldest=next(iter(app.state.capture_previews))
            app.state.capture_previews.pop(oldest,None);app.state.capture_revisions.pop(oldest,None)
        app.state.capture_revisions[token]={path:file_revision(path) for path in paths}

    @app.post("/api/v1/capture/screenshot")
    async def capture_screenshot(request:Request):
        body=await request.json();screen=capture_screen(body);ok,encoded=cv2.imencode(".png",screen)
        return {"image":"data:image/png;base64,"+base64.b64encode(encoded).decode(),"width":screen.shape[1],"height":screen.shape[0]}

    @app.post('/api/v1/swipe-tests/screenshot')
    async def swipe_screenshot():
        if device is None:raise ValueError('请先连接设备')
        try:lease.acquire('swipe-screenshot')
        except RuntimeError as exc:raise ConflictError(str(exc)) from exc
        try:
            screen=await asyncio.to_thread(capture_screen,{})
            capture_token=secrets.token_hex(16)
            serial=getattr(device,'serial',device.__class__.__name__)
            swipe_captures.clear()
            swipe_captures[capture_token]=(time.monotonic(),serial)
            return {'image':image_url(screen),'serial':serial,'capture_token':capture_token}
        finally:lease.release('swipe-screenshot')

    @app.post('/api/v1/swipe-tests')
    async def start_swipe_test(request:Request):
        body=await request.json()
        capture=swipe_captures.pop(str(body.get('capture_token','')),None)
        if not capture or time.monotonic()-capture[0]>120 or capture[1]!=body.get('serial'):
            raise ValueError('请重新取得当前设备截图，再确认测试')
        return swipe_tests.start(body)

    @app.get('/api/v1/swipe-tests/{test_id}')
    async def swipe_status(test_id:str):
        return swipe_tests.state(test_id,heartbeat=True)

    @app.post('/api/v1/swipe-tests/{test_id}/stop')
    async def stop_swipe_test(test_id:str):
        return swipe_tests.stop(test_id)

    @app.get('/api/v1/swipe-tests/{test_id}/frames/{index}')
    async def swipe_frame(test_id:str,index:int):
        from fastapi.responses import Response
        if index<0:raise ValueError('帧索引无效')
        try:data=swipe_tests.frame(test_id,index)
        except IndexError:raise HTTPException(404,detail='录屏帧不存在')
        return Response(data,media_type='image/jpeg',headers={'Cache-Control':'no-store'})

    @app.post('/api/v1/swipe-assets/{kind}/{document_id}/preview')
    async def preview_swipe(kind:str,document_id:str,request:Request):
        body=await request.json()
        with asset_service.lock:
            result,_=capture_preset(asset_service,kind,document_id,body,swipe_tests)
            key=secrets.token_hex(16)
            if len(swipe_previews)>=8:swipe_previews.pop(next(iter(swipe_previews)))
            swipe_previews[key]=(time.monotonic(),kind,document_id,body,result['revision'])
            return {**result,'preview_token':key}

    @app.post('/api/v1/swipe-assets/{kind}/{document_id}/commit')
    async def commit_swipe(kind:str,document_id:str,request:Request):
        body=await request.json()
        if body.get('confirmed') is not True:raise ValueError('请确认保存预览')
        saved=swipe_previews.pop(str(body.get('preview_token','')),None)
        if not saved or saved[1:3]!=(kind,document_id) or time.monotonic()-saved[0]>600:
            raise ConflictError('保存预览已过期，请重新预览')
        with asset_service.lock:
            if asset_service.fingerprint()!=saved[4]:raise ConflictError('素材或引用已变化，请重新预览')
            _,updates=capture_preset(asset_service,kind,document_id,saved[3],swipe_tests)
            asset_service.write(kind,document_id,updates)
            return asset_service.list(kind,document_id)

    @app.post("/api/v1/capture/{capture_mode}/match")
    async def capture_match(capture_mode:str,request:Request):
        allowed={'task-template','scene-template','scene-anchor','popup-template','popup-anchor'}
        if capture_mode not in allowed:raise HTTPException(400,"该采集模式不支持即时 Match")
        body=await request.json()
        try:
            from ..collector import SearchRegionMode,region_for,validate_rect
            from ..vision import VisionEngine
            if not body.get('template_image') or not body.get('screen_image'):
                raise ValueError('即时 Match 必须提供模板来源图片和复验截图')
            template_screen=capture_screen({'image':body.get('template_image')})
            screen=capture_screen({'image':body.get('screen_image')})
            rect=tuple(map(int,body['template_rect']));validate_rect(rect,config.width,config.height,'模板区域')
            mode=SearchRegionMode(str(body.get('search_mode','padding')))
            padding=int(body.get('padding',80))
            manual=tuple(map(int,body['search_rect'])) if body.get('search_rect') else None
            normalized=region_for(mode,rect,padding,manual,config.width,config.height)
            region=(0,0,config.width,config.height) if normalized is None else (normalized['x'],normalized['y'],normalized['x']+normalized['width'],normalized['y']+normalized['height'])
            threshold=float(body.get('threshold',.97))
            if not 0<threshold<=1:raise ValueError('阈值必须在 (0,1] 范围')
            x1,y1,x2,y2=rect;template=template_screen[y1:y2,x1:x2].copy()
            matches,best=VisionEngine((config.width,config.height)).find_all_arrays(screen,template,region,threshold)
            return {'matches':[{'rectangle':list(item.bounds),'center':list(item.center),'confidence':item.confidence} for item in matches],
                    'best_confidence':best,'threshold':threshold,'search_region':list(region),'template_region':list(rect),
                    'matched':bool(matches),'verification_source':str(body.get('verification_source') or 'static')}
        except Exception as exc:return failure(exc)

    @app.post("/api/v1/capture/{capture_mode}/preview")
    async def capture_preview(capture_mode:str,request:Request):
        from ..collector import ManifestEditor,CaptureWriter,TaskTemplateCapture,SceneAnchorCapture,OcrRegionCapture,SearchRegionMode
        body=await request.json();screen=capture_screen(body);data=body.get("capture") or {}
        editor=ManifestEditor(config.tasks_path,config.scenes_path,Path("screenshots/captures"));writer=CaptureWriter(editor)
        try:
            kind=body.get('kind') or ('scene' if capture_mode.startswith('scene') else 'popup' if capture_mode.startswith('popup') else 'task')
            owner=str(body.get('scene') if kind=='scene' else body.get('popup') if kind=='popup' else body.get('task'))
            documents,root=asset_service.owner(kind,owner)
            source=asset_service.fingerprint()
            if capture_mode=='task-template' and kind!='task' or capture_mode.startswith('scene') and kind!='scene' or capture_mode.startswith('popup') and kind!='popup':raise ValueError('素材与文档类型不一致')
            if capture_mode in {'popup-anchor','popup-template'}:
                item_id=str(data.get('anchor_id') if capture_mode=='popup-anchor' else data.get('template_id'))
                if not re.fullmatch(r'[a-z0-9][a-z0-9-]*',item_id):raise ValueError('素材 ID 无效')
                rect=tuple(map(int,data['template_rect']));x1,y1,x2,y2=rect
                if not (0<=x1<x2<=config.width and 0<=y1<y2<=config.height):raise ValueError('模板区域越界或为空')
                directory='anchors' if capture_mode=='popup-anchor' else str(data.get('relative_directory') or 'actions')
                path=asset_service.path(kind,owner,f'{directory}/{item_id}.png');asset_service.assert_mutable(kind,owner,path.relative_to(root).as_posix())
                ok,encoded=cv2.imencode('.png',screen[y1:y2,x1:x2])
                if not ok:raise ValueError('无法编码素材')
                raw=documents.load(owner).raw;updates={path:encoded.tobytes()};region_value=None
                search_mode=data.get('search_mode','padding')
                if search_mode=='manual' and data.get('search_rect'):
                    sx1,sy1,sx2,sy2=map(int,data['search_rect']);region_value={'x':sx1,'y':sy1,'width':sx2-sx1,'height':sy2-sy1}
                elif search_mode=='padding':
                    padding=int(data.get('padding',80));sx1=max(0,x1-padding);sy1=max(0,y1-padding);sx2=min(config.width,x2+padding);sy2=min(config.height,y2+padding);region_value={'x':sx1,'y':sy1,'width':sx2-sx1,'height':sy2-sy1}
                if capture_mode=='popup-template':
                    proposed=json.loads(json.dumps(raw));entry={'file':path.relative_to(root).as_posix(),'threshold':float(data.get('threshold',.97))}
                    if region_value:entry['region']=region_value
                    offset={'x':int(data.get('offset_x',0)),'y':int(data.get('offset_y',0))}
                    if offset!={'x':0,'y':0}:entry['offset']=offset
                    proposed.setdefault('templates',{})[item_id]=entry
                    documents._validate(root,yaml.safe_dump(proposed,allow_unicode=True,sort_keys=False),{path});updates[root/documents.filename]=yaml.safe_dump(proposed,allow_unicode=True,sort_keys=False).encode()
                meta=asset_service.metadata(root);file=path.relative_to(root).as_posix();meta[file]={**meta.get(file,{}),'kind':capture_mode,'name':data.get('name') or item_id,'threshold':float(data.get('threshold',.97)),**({'region':region_value} if region_value else {})};updates[root/'assets.metadata.json']=json.dumps(meta,ensure_ascii=False,indent=2).encode()
                token=secrets.token_urlsafe(18);app.state.capture_previews[token]=(kind,owner,source,updates,file);remember_capture(token,list(updates))
                return {'preview_token':token,'summary':f'{capture_mode}: {file}','image':image_url(screen[y1:y2,x1:x2]),'previous_image':'data:image/png;base64,'+base64.b64encode(path.read_bytes()).decode() if path.is_file() else None}
            if capture_mode=="task-template":
                cap=TaskTemplateCapture(str(data["template_id"]),str(data.get("relative_directory","states")),tuple(data["template_rect"]),SearchRegionMode(data.get("search_mode","padding")),int(data.get("padding",80)),tuple(data["search_rect"]) if data.get("search_rect") else None,float(data.get("threshold",.97)),int(data.get("offset_x",0)),int(data.get("offset_y",0)),str(data.get("task_name","")))
                diff=editor.preview_task_template(screen,str(body["task"]),cap)
            elif capture_mode=="scene-anchor":
                cap=TaskTemplateCapture(str(data['anchor_id']),'anchors',tuple(data['template_rect']),SearchRegionMode(data.get('search_mode','padding')),int(data.get('padding',80)),tuple(data['search_rect']) if data.get('search_rect') else None,float(data.get('threshold',.97)))
                diff=editor.preview_scene_template(screen,owner,cap)
            elif capture_mode=="scene-template":
                cap=TaskTemplateCapture(str(data["template_id"]),str(data.get("relative_directory","actions")),tuple(data["template_rect"]),SearchRegionMode(data.get("search_mode","padding")),int(data.get("padding",80)),tuple(data["search_rect"]) if data.get("search_rect") else None,float(data.get("threshold",.97)),int(data.get("offset_x",0)),int(data.get("offset_y",0)))
                diff=editor.preview_scene_template(screen,str(body["scene"]),cap)
            elif capture_mode=="ocr-region":
                pattern=str(data.get("pattern","")) or "(?!)"
                cap=OcrRegionCapture(str(data["recipe_id"]),tuple(data["region"]),float(data.get("minimum_confidence",.8)),data.get("preprocess") or {},pattern,data.get("defaults") or {},str(data.get("sample_text","")),float(data.get("sample_confidence",0)),bool(data.get("sample_matched",False)),data.get("sample_groups") or {},str(data.get("task_name","")))
                doc=documents.load(owner)
                recipe=writer._ocr_documents(doc.raw['id'],cap,source=doc.raw)[4]
                TaskDefinitionLoader().load_raw(recipe,root)
                path=asset_service.path(kind,owner,f'ocr/{cap.recipe_id}.yaml')
                asset_service.assert_mutable(kind,owner,path.relative_to(root).as_posix())
                updates={path:yaml.safe_dump(recipe,allow_unicode=True,sort_keys=False).encode()}
                token=secrets.token_urlsafe(18);app.state.capture_previews[token]=(kind,owner,source,updates,path.relative_to(root).as_posix())
                remember_capture(token,[path])
                return {'preview_token':token,'summary':'只保存 OCR 配方，不修改工作流。\n'+updates[path].decode()}
            else:raise ValueError("未知采集模式")
            file=diff.image_path.relative_to(root).as_posix()
            asset_service.path(kind,owner,file)
            asset_service.assert_mutable(kind,owner,file)
            proposed=strict_load(diff.new_text)
            asset_service.guard_document(kind,owner,documents.load(owner).raw,proposed)
            asset_service.validate(proposed,root,{diff.image_path:diff.image_bytes})
            meta=asset_service.metadata(root);meta[file]={**meta.get(file,{}),'kind':capture_mode,'name':data.get('name') or data.get('template_id') or data.get('anchor_id')}
            updates={diff.manifest_path:diff.new_text.encode(),diff.image_path:diff.image_bytes,root/'assets.metadata.json':json.dumps(meta,ensure_ascii=False,indent=2).encode()}
            token=secrets.token_urlsafe(18);app.state.capture_previews[token]=(kind,owner,source,updates,file)
            remember_capture(token,[diff.manifest_path,diff.image_path])
            x1,y1,x2,y2=data["template_rect"]
            return {"preview_token":token,"summary":diff.summary(),"image":image_url(screen[y1:y2,x1:x2]),
                    "previous_image":"data:image/png;base64,"+base64.b64encode(diff.image_path.read_bytes()).decode() if diff.image_path.is_file() else None}
        except Exception as exc:return failure(exc)

    @app.post("/api/v1/capture/ocr-test")
    def ocr_test(body:dict):
        import re
        from ..geometry import PixelRegion
        try:
            screen=capture_screen(body)
            x1,y1,x2,y2=map(int,body["region"])
            if not (0<=x1<x2<=config.width and 0<=y1<y2<=config.height):
                raise ValueError("OCR 区域越界或为空")
            with ocr_lock:
                result=ocr_service.recognize(screen,PixelRegion(x1,y1,x2-x1,y2-y1),body.get("preprocess"))
            pattern=body.get("pattern","")
            if not isinstance(pattern,str):raise ValueError("Python 正则必须是字符串")
            configured=bool(pattern.strip())
            match=re.search(pattern,result.text) if configured else None
            groups=match.groupdict() if match else {}
            defaults=body.get("defaults") or {}
            resolved={name:(groups.get(name) if groups.get(name) is not None else default) for name,default in defaults.items()}
            resolved.update({name:value for name,value in groups.items() if value is not None})
            from ..ocr.service import preprocess_image
            crop=screen[y1:y2,x1:x2]
            return {"text":result.text,"confidence":result.confidence,"accepted":result.confidence>=float(body.get("minimum_confidence",.8)),
                    "regex_configured":configured,"matched":match is not None,"groups":groups,"numbered_groups":list(match.groups()) if match else [],"resolved_groups":resolved,
                    "crop":image_url(crop),"processed":image_url(preprocess_image(crop,body.get("preprocess")))}
        except Exception as exc:return failure(exc)

    @app.post("/api/v1/capture/commit")
    async def capture_commit(request:Request):
        from ..collector import ManifestEditor,CaptureWriter
        body=await request.json();token=str(body.get("preview_token",""));item=app.state.capture_previews.pop(token,None)
        if item is None:raise HTTPException(409,"采集预览已失效")
        app.state.capture_revisions.pop(token,None)
        kind,owner,source,updates,file=item
        with service._write_lock:
            if asset_service.fingerprint()!=source:raise ConflictError('预览后素材或引用已变化，请重新预览')
            asset_service.assert_mutable(kind,owner,file)
            documents,root=asset_service.owner(kind,owner)
            if root/documents.filename in updates:
                proposed=strict_load(updates[root/documents.filename])
                asset_service.guard_document(kind,owner,documents.load(owner).raw,proposed)
                asset_service.validate(proposed,root,updates)
            asset_service.write(kind,owner,updates)
            return {'file':file,'document':{**_document(documents.load(owner)),'kind':kind}}
    @app.post("/api/v1/recognize")
    async def recognize(request:Request):
        body=await request.json(); task_id=str(body.get("document_id") or body.get("task"))
        kind=str(body.get("document_kind","task"));target=body.get("target")
        screen=capture_screen(body)
        from ..vision import VisionEngine,TemplateSpec
        from ..workflow.executor import _template_spec
        from ..geometry import PixelRegion,NormalizedRegion
        vision=VisionEngine((config.width,config.height))
        documents={'task':service,'scene':scene_service,'popup':popup_service}.get(kind)
        if documents is None:raise HTTPException(400,"未知文档类型")
        task_def=TaskDefinitionLoader().load_file(documents._root(task_id)/documents.filename)
        if target and target.get('type')=='ocr-recipe':
            from .assets import nodes
            file=str(target.get('file') or f"ocr/{target.get('id','')}.yaml")
            path=(documents._root(task_id)/file).resolve();root=documents._root(task_id)
            if not path.is_relative_to(root) or path.parent!=root/'ocr' or not path.is_file():raise HTTPException(400,"未知 OCR 配方")
            recipe=strict_load(path.read_text(encoding='utf-8')) or {}
            TaskDefinitionLoader().load_raw(recipe,path.parent)
            ocr_node=next((node for _,node in nodes(recipe) if node.get('type')=='ocr'),None)
            regex_node=next((node for _,node in nodes(recipe) if node.get('type')=='regex'),None)
            if ocr_node is None:raise HTTPException(400,"OCR 配方缺少 OCR 节点")
            region_data=body.get('region',ocr_node.get('region') or {'x':0,'y':0,'width':config.width,'height':config.height})
            region=PixelRegion(**region_data);region.validate(config.width,config.height)
            preprocess=body.get('preprocess',ocr_node.get('preprocess') or {})
            result=ocr_service.recognize(screen,region,preprocess)
            minimum=float(body.get('threshold',ocr_node.get('minimum_confidence',.8)))
            pattern=body.get('pattern',regex_node.get('pattern','') if regex_node else '')
            if not isinstance(pattern,str):raise HTTPException(400,"Python 正则必须是字符串")
            match=re.search(pattern,result.text) if pattern.strip() else None
            crop=screen[region.y:region.y+region.height,region.x:region.x+region.width]
            from ..ocr.service import preprocess_image
            annotated=screen.copy();cv2.rectangle(annotated,(region.x,region.y),(region.x+region.width-1,region.y+region.height-1),(0,165,255),3)
            ok,encoded=cv2.imencode('.png',annotated)
            return {'ocr':{'text':result.text,'confidence':result.confidence,'accepted':result.confidence>=minimum,'regex_configured':bool(pattern.strip()),'matched':match is not None,'groups':match.groupdict() if match else {}},'screen':('data:image/png;base64,'+base64.b64encode(encoded).decode()) if ok else None,'region':{'x':region.x,'y':region.y,'width':region.width,'height':region.height},'crop':image_url(crop),'processed':image_url(preprocess_image(crop,preprocess))}
        specs={name:_template_spec(task_def,name) for name in task_def.templates}
        if target and target.get('type')=='anchor':
            if kind=='task':raise HTTPException(400,"普通任务没有识别锚点")
            manifest=documents.properties(task_id)['raw'];file=str(target.get('file',''))
            anchor=next((item for item in manifest.get('anchors',[]) if item.get('file')==file),None)
            if anchor is None:raise HTTPException(400,"未知识别锚点")
            path=(documents._root(task_id)/file).resolve();root=documents._root(task_id)
            if not path.is_relative_to(root) or not path.is_file():raise HTTPException(400,"锚点图片不存在或路径越界")
            region=anchor.get('region')
            if region:
                r=PixelRegion(**region);r.validate(config.width,config.height)
                normalized=NormalizedRegion(r.x/config.width,r.y/config.height,(r.x+r.width)/config.width,(r.y+r.height)/config.height)
            else:normalized=NormalizedRegion(0,0,1,1)
            specs={file:TemplateSpec(file,path,file,normalized,float(anchor.get('threshold',.86)))}
        elif target:
            template_id=str(target.get('id',''))
            if target.get('type')!='workflow-template' or template_id not in specs:raise HTTPException(400,"未知工作流模板")
            specs={template_id:specs[template_id]}
        selected=list(specs) if target else body.get("templates") or list(specs)
        result={}
        diagnostics={}
        annotated=screen.copy()
        temporary_rect=body.get('template_rect')
        temporary_template=None
        if temporary_rect is not None:
            from ..collector import validate_rect
            if not isinstance(temporary_rect,list) or len(temporary_rect)!=4 or any(type(value) is not int for value in temporary_rect):raise HTTPException(400,'template_rect 必须为四个整数')
            validate_rect(tuple(temporary_rect),config.width,config.height,'模板区域')
            tx1,ty1,tx2,ty2=temporary_rect;temporary_template=screen[ty1:ty2,tx1:tx2]
        for template_id in selected:
            if template_id not in specs:raise HTTPException(400,"未知模板 ID")
            spec=specs[str(template_id)]
            override=(body.get("overrides") or {}).get(template_id,{})
            if target and 'threshold' in body:override={**override,'threshold':body['threshold']}
            if "threshold" in override:
                threshold=float(override["threshold"])
                if not 0<threshold<=1:raise HTTPException(400,"threshold 必须在(0,1]")
                spec=replace(spec,threshold=threshold)
            if "region" in override:
                region=override["region"]
                if region is None:spec=replace(spec,region=NormalizedRegion(0,0,1,1))
                else:
                    r=PixelRegion(**region);r.validate(config.width,config.height)
                    spec=replace(spec,region=NormalizedRegion(r.x/config.width,r.y/config.height,(r.x+r.width)/config.width,(r.y+r.height)/config.height))
            bounds=spec.region.pixels(config.width,config.height)
            if temporary_template is None:
                matches=vision.find_all(screen,spec);best_confidence=vision.best_confidence(screen,spec)
            else:
                matches,best_confidence=vision._find_all_arrays(screen,temporary_template,bounds,spec.threshold,.3,spec)
            diagnostics[str(template_id)]={"count":len(matches),"best_confidence":best_confidence,"threshold":spec.threshold,"region":bounds}
            cv2.rectangle(annotated,bounds[:2],bounds[2:],(255,100,0),1)
            result[str(template_id)]=[{"confidence":m.confidence,"center":m.center,"rectangle":m.bounds,"index":i} for i,m in enumerate(matches)]
            for i,m in enumerate(matches):
                x1,y1,x2,y2=m.bounds
                cv2.rectangle(annotated,(x1,y1),(x2,y2),(0,255,0),2)
                cv2.circle(annotated,m.center,4,(0,0,255),-1)
                cv2.putText(annotated,f"{i}: {m.confidence:.3f}",(x1,max(12,y1)),cv2.FONT_HERSHEY_SIMPLEX,.4,(0,255,0),1)
        ok,encoded=cv2.imencode(".png",annotated)
        return {"matches":result,"diagnostics":diagnostics,"screen":"data:image/png;base64,"+base64.b64encode(encoded).decode() if ok else None}

    @app.post("/api/v1/runs")
    async def start_run(request:Request):
        if runs is None:raise HTTPException(503,"当前工作台未连接设备")
        body=await request.json()
        if body.get("mode")=="execute" and body.get("execute_serial")!=config.serial:raise HTTPException(400,"execute 必须确认当前设备 serial")
        try:
            with service._write_lock:session=runs.start(str(body.get("task")),str(body.get("mode","dry-run")),set(body.get("breakpoints") or []),body.get("execute_unlock"),body.get("inputs"),str(body.get('workflow','main')),body.get('interrupts'),body.get('as_workflow') is True,str(body.get('document_kind','task')),body.get('ensure_home_before',True),body.get('ensure_home_after',True))
            return {"id":session.id,"task_id":session.task_id,"mode":session.mode,"status":session.status}
        except Exception as exc:return failure(exc)

    @app.post("/api/v1/recognize/scenes")
    def recognize_scenes(body:dict):
        from ..scenes import SceneLoader, SceneRecognizer
        from ..vision import VisionEngine
        try:
            catalog=SceneLoader().load(config.scenes_path)
            screen=capture_screen(body);recognizer=SceneRecognizer(VisionEngine((config.width,config.height)),catalog)
            detailed=recognizer.recognize_detailed(screen);result=detailed["observation"];selected_id=str(body.get("scene_id") or "")
            if selected_id not in catalog.scenes:raise ValueError("未知 Scene ID")
            scene=catalog.scenes[selected_id];path=tuple(reversed(catalog.ancestors(selected_id)))+(selected_id,)
            anchor_details=detailed["details"].get(selected_id,[])
            selected={"id":scene.id,"name":scene.name,"parent":scene.parent,"path":list(path),"contains":any(selected_id in item.path for item in result.candidates),"anchors":anchor_details}
            return {"screen":image_url(screen),"selected_scene":selected,"primary":result.primary,"ambiguous":result.ambiguous,"contains":selected["contains"],"candidates":[asdict(item) for item in result.candidates],"top_three":[asdict(item) for item in result.candidates[:3]],"diagnostics":detailed["details"]}
        except Exception as exc:return failure(exc)

    @app.get("/api/v1/runs/{run_id}")
    def run_state(run_id:str):
        if runs is None:raise HTTPException(503,"当前工作台未连接设备")
        try:
            session=runs.get(run_id)
            return {"id":session.id,"task_id":session.task_id,"mode":session.mode,"status":"paused" if session.controller.paused else session.status,"result":str(session.result),"snapshot":session.snapshot or runs.sink.snapshot(),"documents":session.documents,"confirmation":session.confirmation.pending}
        except Exception as exc:return failure(exc)

    @app.post("/api/v1/runs/{run_id}/{command}")
    async def run_command(run_id:str,command:str,request:Request):
        if runs is None:raise HTTPException(503,"当前工作台未连接设备")
        body=await request.json()
        try:runs.command(run_id,command,**body);return {"ok":True}
        except Exception as exc:return failure(exc)

    @app.websocket("/api/v1/events")
    async def events(websocket:WebSocket):
        supplied=websocket.query_params.get("token") or ""
        if not secrets.compare_digest(supplied,session_token) or not local_origin(websocket.headers.get("origin"),websocket.headers.get("host","")):
            await websocket.close(code=4401);return
        await websocket.accept()
        if runs is None:
            await websocket.send_json({"type":"unavailable","payload":{}});await websocket.close();return
        subscriber=runs.sink.subscribe()
        observed_run=runs._active
        try:
            while True:
                try:event=await asyncio.to_thread(subscriber.get,True,1)
                except Exception:
                    await websocket.send_json({"type":"heartbeat"});continue
                await websocket.send_text(json.dumps({"sequence":event.sequence,"type":event.type,"timestamp":event.timestamp,"payload":event.payload},default=str,ensure_ascii=False))
                if event.type=='run-started':observed_run=event.payload['run_id']
        except Exception:pass
        finally:
            runs.sink.unsubscribe(subscriber)
            last_connection=not runs.sink._subscribers
            if daemon and daemon.confirmation.pending and last_connection:
                daemon.confirmation.cancel()
            if runs._active is not None and (last_connection or runs._active==observed_run):
                try:runs.command(runs._active,"stop")
                except Exception:pass
    @app.get("/api/v1/daemon/state")
    def daemon_state():return daemon.snapshot() if daemon else {"status":"unavailable"}

    @app.get('/api/v1/automation')
    def automation_document():return automation_service.load()

    @app.get('/api/v1/interrupts')
    def interrupt_documents():
        from ..orchestration.interrupts import load_interrupts
        return [{'id':key,**interrupt_service(key).load()} for key in load_interrupts(config.interrupts_path)]

    @app.get('/api/v1/interrupts/{popup_id}')
    def interrupt_document(popup_id:str):return interrupt_service(popup_id).load()

    @app.post('/api/v1/interrupts/{popup_id}/asset')
    async def upload_interrupt_asset(popup_id:str,request:Request):
        body=await request.json();documents=interrupt_service(popup_id)
        decoded=base64.b64decode(str(body.get('image','')).split(',')[-1],validate=True)
        import numpy as np
        image=cv2.imdecode(np.frombuffer(decoded,dtype=np.uint8),cv2.IMREAD_COLOR)
        if image is None or not 1<=image.shape[0]<=1280 or not 1<=image.shape[1]<=720:raise ValueError('入口模板须为不超过720×1280的有效图片')
        ok,encoded=cv2.imencode('.png',image)
        if not ok:raise ValueError('无法编码入口素材')
        # Content-addressed names keep existing running definitions and assets unchanged.
        name='entry-'+hashlib.sha256(encoded.tobytes()).hexdigest()[:16]+'.png'
        root=documents.config.automation_path.parent
        with documents.lock:
            root.mkdir(parents=True,exist_ok=True)
            path=root/name
            if path.exists() and not path.resolve().is_relative_to(root.resolve()):raise ValueError('素材路径越界')
            if not path.exists():
                with path.open('xb') as file:file.write(encoded.tobytes())
        return {'file':name,'width':image.shape[1],'height':image.shape[0]}

    @app.post('/api/v1/interrupts/{popup_id}/preview')
    async def preview_interrupt(popup_id:str,request:Request):
        body=await request.json();result=interrupt_service(popup_id).preview(str(body.get('source_revision','')),str(body.get('yaml_text','')))
        token=secrets.token_urlsafe(24)
        if len(app.state.task_previews)>=32:app.state.task_previews.pop(next(iter(app.state.task_previews)))
        app.state.task_previews[token]=(time.monotonic(),'interrupt:'+popup_id,result['revision'],result['yaml_text'])
        return {**result,'preview_token':token}

    @app.put('/api/v1/interrupts/{popup_id}')
    async def save_interrupt(popup_id:str,request:Request):
        body=await request.json();item=app.state.task_previews.pop(str(body.get('preview_token','')),None)
        expected=('interrupt:'+popup_id,str(body.get('source_revision','')),str(body.get('yaml_text','')))
        if body.get('confirmed') is not True or item is None or time.monotonic()-item[0]>600 or item[1:]!=expected:raise HTTPException(409,'弹窗定义预览已失效')
        return interrupt_service(popup_id).commit(expected[1],expected[2])

    @app.post('/api/v1/automation/preview')
    async def preview_automation(request:Request):
        body=await request.json()
        result=automation_service.preview(str(body.get('source_revision','')),str(body.get('yaml_text','')))
        token=secrets.token_urlsafe(24)
        if len(app.state.task_previews)>=32:app.state.task_previews.pop(next(iter(app.state.task_previews)))
        app.state.task_previews[token]=(time.monotonic(),'automation',result['revision'],result['yaml_text'])
        return {**result,'preview_token':token}

    @app.put('/api/v1/automation')
    async def save_automation(request:Request):
        body=await request.json();item=app.state.task_previews.pop(str(body.get('preview_token','')),None)
        expected=('automation',str(body.get('source_revision','')),str(body.get('yaml_text','')))
        if body.get('confirmed') is not True or item is None or time.monotonic()-item[0]>600 or item[1:]!=expected:raise HTTPException(409,'执行方案预览已失效')
        return automation_service.commit(expected[1],expected[2])

    @app.post("/api/v1/daemon/start")
    async def daemon_start(request:Request):
        if daemon is None:raise HTTPException(503,"当前工作台未连接设备")
        from ..runtime import RunMode
        body=await request.json()
        if body.get("mode")=="execute" and body.get("execute_unlock")!=body.get("profile","default"):
            raise HTTPException(400,"execute 调度必须再次输入 profile ID")
        if body.get("mode")=="execute" and body.get("execute_serial")!=config.serial:raise HTTPException(400,"execute 调度必须确认设备 serial")
        try:
            with service._write_lock:daemon.start(str(body.get("profile","default")),RunMode(str(body.get("mode","confirm"))),body.get('inputs'))
            return daemon.snapshot()
        except Exception as exc:return failure(exc)

    @app.post("/api/v1/daemon/pause")
    def daemon_pause():
        if daemon is None:raise HTTPException(503,"当前工作台未连接设备")
        daemon.pause();return daemon.snapshot()

    @app.post("/api/v1/daemon/stop")
    def daemon_stop():
        if daemon is None:raise HTTPException(503,"当前工作台未连接设备")
        daemon.stop();return daemon.snapshot()

    @app.post("/api/v1/daemon/confirm")
    async def daemon_confirm(request:Request):
        if daemon is None:raise HTTPException(503,"当前工作台未连接设备")
        body=await request.json()
        daemon.confirmation.answer(str(body.get("confirmation_id")),body.get("accepted") is True,body.get("choice"))
        return {"ok":True}


    @app.get("/api/v1/logs")
    def logs():
        root=config.logs_path.resolve();items=[]
        if root.exists():
            for path in sorted(root.glob("*.log"),key=lambda p:p.stat().st_mtime,reverse=True):items.append({"name":path.name,"size":path.stat().st_size})
        failures=[];failure_root=config.failure_path.resolve()
        if failure_root.exists():
            for path in sorted(failure_root.glob("*.png"),key=lambda p:p.stat().st_mtime,reverse=True):failures.append({"name":path.name,"size":path.stat().st_size})
        return {"logs":items,"failures":failures}

    @app.get("/api/v1/logs/{kind}/{name}")
    def log_file(kind:str,name:str):
        root=(config.logs_path if kind=="log" else config.failure_path).resolve()
        path=(root/name).resolve()
        if path.parent!=root or path.suffix!=(".log" if kind=="log" else ".png"):
            raise HTTPException(400,"日志路径无效")
        if not path.is_file():raise HTTPException(404,"文件不存在")
        if kind=="log":return {"text":path.read_text(encoding="utf-8",errors="replace")[-200000:]}
        return FileResponse(path)
    static=Path(__file__).with_name("static")
    @app.get("/")
    def index():return FileResponse(static/"index.html",headers={"Cache-Control":"no-store"})
    app.mount("/static",StaticFiles(directory=static),name="static")
    return app


def run_workbench(config, *, task_id: str | None=None, port: int=0, open_browser: bool=True, context_factory=None, device=None, section: str = "editor", capture_mode: str | None = None, image_path: Path | None = None, scene_id: str | None = None) -> None:
    try:import uvicorn
    except ImportError as exc:raise RuntimeError("工作台依赖未安装，请执行 uv sync --extra workbench") from exc
    import socket
    if port==0:
        sock=socket.socket();sock.bind(("127.0.0.1",0));port=sock.getsockname()[1];sock.close()
    token=os.environ.get("SHENGSHU_WORKBENCH_TEST_TOKEN") or secrets.token_urlsafe(32)
    initial={"section":section,"capture_mode":capture_mode,"image_path":str(image_path) if image_path else None,"scene":scene_id}
    app=create_app(config,token=token,context_factory=context_factory,device=device,initial=initial)
    route=f"/?token={token}&section={section}"+(f"&task={task_id}" if task_id else "")
    url=f"http://127.0.0.1:{port}{route}"
    print(f"工作台访问地址（仅本机，请勿分享）: {url}")
    if open_browser:threading.Timer(.5,lambda:webbrowser.open(url)).start()
    uvicorn.run(app,host="127.0.0.1",port=port,log_level="warning")












