from __future__ import annotations

import asyncio
import base64
import json
import hashlib
import os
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

from .documents import ConflictError, TaskDocumentService
from .security import DeviceLease, local_origin
from ..workflow import NodeTypeRegistry, TaskDefinitionLoader, TaskValidationError


def _document(value):
    data=asdict(value)
    return data


def create_app(config, *, token: str | None = None, context_factory=None, initial: dict[str, Any] | None = None):
    try:
        from fastapi import FastAPI, Header, HTTPException, Request, WebSocket
        from fastapi.responses import FileResponse
        from fastapi.staticfiles import StaticFiles
        globals()["Request"], globals()["WebSocket"] = Request, WebSocket
    except ImportError as exc:
        raise RuntimeError("工作台依赖未安装，请执行 uv sync --extra workbench") from exc

    session_token=token or secrets.token_urlsafe(32)
    service=TaskDocumentService(config.tasks_path)
    lease=DeviceLease()
    from .runs import RunManager
    runs = RunManager(config.tasks_path, context_factory, lease) if context_factory is not None else None
    from .daemon import DaemonManager
    daemon = DaemonManager(config, context_factory, lease, runs.sink) if runs is not None else None
    @asynccontextmanager
    async def lifespan(_app):
        try:yield
        finally:
            if runs:runs.close()
            if daemon:daemon.stop()

    app=FastAPI(title="圣树唤歌可视化工作台", docs_url=None, redoc_url=None, lifespan=lifespan)
    from fastapi.responses import JSONResponse
    @app.exception_handler(HTTPException)
    async def http_error(_request,exc):
        detail=exc.detail if isinstance(exc.detail,dict) else {"message":str(exc.detail)}
        return JSONResponse({"code":detail.get("code",f"http-{exc.status_code}"),"message":detail.get("message",str(exc.detail)),"errors":detail.get("errors",[])},status_code=exc.status_code,headers=exc.headers)
    @app.exception_handler(ValueError)
    async def invalid_input(_request,exc):
        return JSONResponse({"code":"invalid-input","message":str(exc)},status_code=422)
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
        if context_factory is None:return {**data,"ok":False,"checks":"未连接设备"}
        output=io.StringIO()
        try:
            with contextlib.redirect_stdout(output):code=_doctor(config,context_factory().device)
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
        nonlocal config,context_factory
        from ..cli import _context
        from ..device import AdbDevice,SynchronizedDevice
        from ..runtime import RunMode
        item=app.state.device_previews.pop(str(body.get("preview_token","")),None)
        if not item or time.monotonic()-item[0]>600 or config.serial!=item[1]:raise HTTPException(409,"设备预览已失效")
        try:lease.acquire("device-switch")
        except RuntimeError as exc:return failure(exc)
        try:
            device=SynchronizedDevice(AdbDevice(item[2],config.adb_path))
            if not device.is_online() or device.display_size()!=(720,1280):raise ValueError("目标设备不在线或分辨率不是720×1280")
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
    def assets(task_id:str):
        try:
            doc=service.load(task_id); root=config.tasks_path/task_id
            registered={str(item.get("file")) for item in (doc.raw.get("templates") or {}).values()}
            images=[]
            for path in root.rglob("*.png"):
                relative=path.relative_to(root).as_posix()
                images.append({"file":relative,"registered":relative in registered,"url":f"/api/v1/tasks/{task_id}/asset?file={relative}"})
            return {"templates":doc.raw.get("templates") or {},"images":images,
                    "ocr_recipes":[p.relative_to(root).as_posix() for p in root.glob("ocr/*.yaml")]}
        except Exception as exc:return failure(exc)

    @app.get("/api/v1/tasks/{task_id}/asset")
    def asset(task_id:str,file:str):
        root=service._root(task_id); path=(root/file).resolve()
        try:path.relative_to(root)
        except ValueError:raise HTTPException(400,"素材路径越界")
        if not path.is_file() or path.suffix.lower()!=".png":raise HTTPException(404,"素材不存在")
        return FileResponse(path)

    @app.get("/api/v1/catalog/nodes")
    def nodes():return NodeTypeRegistry().public()

    @app.get("/api/v1/catalog/extensions")
    def extensions(task: str | None = None):
        from ..extensions import VisionFunctionRegistry
        return VisionFunctionRegistry().list(task)

    @app.get("/api/v1/catalog/scenes")
    def scenes():
        output=[]
        if config.scenes_path.exists():
            for path in config.scenes_path.rglob("scene.yaml"):
                try:
                    raw=yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                    output.append({"id":raw.get("id"),"name":raw.get("name"),"parent":raw.get("parent")})
                except (OSError,yaml.YAMLError):pass
        return output

    @app.post("/api/v1/tasks/{task_id}/validate")
    async def validate(task_id:str,request:Request):
        body=await request.json()
        try:
            preview=service.preview(task_id,str(body.get("source_revision","")),str(body.get("yaml_text","")))
            return {"valid":True,"diff":preview.diff}
        except Exception as exc:return failure(exc)

    @app.post("/api/v1/tasks/{task_id}/preview")
    async def preview(task_id:str,request:Request):
        body=await request.json()
        try:
            result=service.preview(task_id,str(body.get("source_revision","")),str(body.get("yaml_text","")))
            current=service.load(task_id).raw
            proposed=yaml.safe_load(result.yaml_text)
            changes=[{"field":key,"before":current.get(key),"after":proposed.get(key)}
                     for key in sorted(set(current)|set(proposed)) if current.get(key)!=proposed.get(key)]
            token=secrets.token_urlsafe(24)
            if len(app.state.task_previews)>=32:app.state.task_previews.pop(next(iter(app.state.task_previews)))
            app.state.task_previews[token]=(time.monotonic(),task_id,result.revision,result.yaml_text,body.get("layout") or {})
            return {"valid":True,"diff":result.diff,"changes":changes,"preview_token":token,"yaml_text":result.yaml_text}
        except Exception as exc:return failure(exc)

    @app.put("/api/v1/tasks/{task_id}")
    async def save(task_id:str,request:Request):
        body=await request.json()
        if body.get("confirmed") is not True:raise HTTPException(400,detail={"code":"confirmation-required","message":"必须确认差异"})
        item=app.state.task_previews.pop(str(body.get("preview_token","")),None)
        expected=(task_id,str(body.get("source_revision","")),str(body.get("yaml_text","")),body.get("layout") or {})
        if item is None or time.monotonic()-item[0]>600 or item[1:]!=expected:
            raise HTTPException(409,detail={"code":"preview-expired","message":"保存内容与预览不一致或预览过期，请重新预览"})
        try:return _document(service.commit(task_id,str(body.get("source_revision","")),str(body.get("yaml_text","")),body.get("layout") or {}))
        except Exception as exc:return failure(exc)

    def capture_screen(body):
        if body.get("image"):
            raw=str(body["image"]).split(",",1)[-1]
            screen=cv2.imdecode(__import__("numpy").frombuffer(base64.b64decode(raw),dtype=__import__("numpy").uint8),cv2.IMREAD_COLOR)
        elif context_factory is not None:
            screen=context_factory().screenshot()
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

    @app.post("/api/v1/capture/{capture_mode}/preview")
    async def capture_preview(capture_mode:str,request:Request):
        from ..collector import ManifestEditor,CaptureWriter,TaskTemplateCapture,SceneAnchorCapture,OcrRegionCapture,SearchRegionMode
        body=await request.json();screen=capture_screen(body);data=body.get("capture") or {}
        editor=ManifestEditor(config.tasks_path,config.scenes_path,Path("screenshots/captures"));writer=CaptureWriter(editor)
        try:
            if capture_mode=="task-template":
                cap=TaskTemplateCapture(str(data["template_id"]),str(data.get("relative_directory","states")),tuple(data["template_rect"]),SearchRegionMode(data.get("search_mode","padding")),int(data.get("padding",80)),tuple(data["search_rect"]) if data.get("search_rect") else None,float(data.get("threshold",.86)),int(data.get("offset_x",0)),int(data.get("offset_y",0)),str(data.get("task_name","")))
                diff=editor.preview_task_template(screen,str(body["task"]),cap)
            elif capture_mode=="scene-anchor":
                cap=SceneAnchorCapture(str(body["scene"]),str(data.get("scene_name","")),data.get("parent"),str(data["anchor_id"]),tuple(data["template_rect"]),SearchRegionMode(data.get("search_mode","padding")),int(data.get("padding",80)),tuple(data["search_rect"]) if data.get("search_rect") else None,float(data.get("threshold",.86)),data.get("return_workflow"))
                diff=editor.preview_scene_anchor(screen,cap)
            elif capture_mode=="scene-template":
                cap=TaskTemplateCapture(str(data["template_id"]),str(data.get("relative_directory","actions")),tuple(data["template_rect"]),SearchRegionMode(data.get("search_mode","padding")),int(data.get("padding",80)),tuple(data["search_rect"]) if data.get("search_rect") else None,float(data.get("threshold",.86)),int(data.get("offset_x",0)),int(data.get("offset_y",0)))
                diff=editor.preview_scene_template(screen,str(body["scene"]),cap)
            elif capture_mode=="ocr-region":
                cap=OcrRegionCapture(str(data["recipe_id"]),tuple(data["region"]),float(data.get("minimum_confidence",.8)),data.get("preprocess") or {},str(data.get("pattern","")),data.get("defaults") or {},str(data.get("sample_text","")),float(data.get("sample_confidence",0)),bool(data.get("sample_matched",False)),data.get("sample_groups") or {},str(data.get("task_name","")))
                token=secrets.token_urlsafe(18);app.state.capture_previews[token]=(capture_mode,str(body["task"]),cap,screen)
                root=service._root(str(body["task"]))
                remember_capture(token,[root/"task.yaml",root/"ocr"/f"{cap.recipe_id}.yaml"])
                return {"preview_token":token,"summary":writer.preview_ocr_recipe(str(body["task"]),cap)}
            else:raise ValueError("未知采集模式")
            token=secrets.token_urlsafe(18);app.state.capture_previews[token]=(capture_mode,diff)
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
            match=re.search(str(body.get("pattern","")),result.text)
            groups=match.groupdict() if match else {}
            defaults=body.get("defaults") or {}
            resolved={name:(groups.get(name) if groups.get(name) is not None else default) for name,default in defaults.items()}
            resolved.update({name:value for name,value in groups.items() if value is not None})
            from ..ocr.service import preprocess_image
            crop=screen[y1:y2,x1:x2]
            return {"text":result.text,"confidence":result.confidence,"accepted":result.confidence>=float(body.get("minimum_confidence",.8)),
                    "matched":match is not None,"groups":groups,"numbered_groups":list(match.groups()) if match else [],"resolved_groups":resolved,
                    "crop":image_url(crop),"processed":image_url(preprocess_image(crop,body.get("preprocess")))}
        except Exception as exc:return failure(exc)

    @app.post("/api/v1/capture/commit")
    async def capture_commit(request:Request):
        from ..collector import ManifestEditor,CaptureWriter
        body=await request.json();token=str(body.get("preview_token",""));item=app.state.capture_previews.pop(token,None)
        if item is None:raise HTTPException(409,"采集预览已失效")
        revisions=app.state.capture_revisions.pop(token,{})
        if any(file_revision(path)!=value for path,value in revisions.items()):
            raise HTTPException(409,"预览后素材或 YAML 已被修改，请重新生成预览")
        editor=ManifestEditor(config.tasks_path,config.scenes_path,Path("screenshots/captures"));writer=CaptureWriter(editor)
        if item[0]=="ocr-region":result=writer.write_ocr_recipe(item[1],item[2],item[3])
        elif item[0]=="task-template":result=writer.write_task_template(item[1])
        elif item[0]=="scene-anchor":result=writer.write_scene_anchor(item[1])
        else:result=writer.write_scene_template(item[1])
        return {key:str(value) if value is not None else None for key,value in result.__dict__.items()}
    @app.post("/api/v1/recognize")
    async def recognize(request:Request):
        body=await request.json(); task_id=str(body.get("task"))
        task_def=TaskDefinitionLoader().load(service._root(task_id))
        screen=capture_screen(body)
        from ..vision import VisionEngine
        from ..workflow.executor import _template_spec
        vision=VisionEngine((config.width,config.height))
        selected=body.get("templates") or list(task_def.templates)
        result={}
        diagnostics={}
        annotated=screen.copy()
        for template_id in selected:
            if template_id not in task_def.templates:raise HTTPException(400,"未知模板 ID")
            spec=_template_spec(task_def,str(template_id))
            override=(body.get("overrides") or {}).get(template_id,{})
            if "threshold" in override:
                threshold=float(override["threshold"])
                if not 0<=threshold<=1:raise HTTPException(400,"threshold 必须在0..1")
                spec=replace(spec,threshold=threshold)
            if "region" in override:
                from ..geometry import PixelRegion, NormalizedRegion
                region=override["region"]
                if region is None:spec=replace(spec,region=NormalizedRegion(0,0,1,1))
                else:
                    r=PixelRegion(**region);r.validate(config.width,config.height)
                    spec=replace(spec,region=NormalizedRegion(r.x/config.width,r.y/config.height,(r.x+r.width)/config.width,(r.y+r.height)/config.height))
            matches=vision.find_all(screen,spec)
            best=vision.match(screen,replace(spec,threshold=0))
            bounds=spec.region.pixels(config.width,config.height)
            diagnostics[str(template_id)]={"count":len(matches),"best_confidence":best.confidence if best else None,"threshold":spec.threshold,"region":bounds}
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
            service._root(str(body.get("task")))
            session=runs.start(str(body.get("task")),str(body.get("mode","dry-run")),set(body.get("breakpoints") or []),body.get("execute_unlock"))
            return {"id":session.id,"task_id":session.task_id,"mode":session.mode,"status":session.status}
        except Exception as exc:return failure(exc)

    @app.post("/api/v1/recognize/scenes")
    def recognize_scenes(body:dict):
        from ..scenes import SceneLoader, SceneRecognizer
        from ..vision import VisionEngine
        try:
            catalog=SceneLoader().load(config.scenes_path)
            result=SceneRecognizer(VisionEngine((config.width,config.height)),catalog).recognize(capture_screen(body))
            return {"primary":result.primary,"ambiguous":result.ambiguous,
                    "candidates":[asdict(item) for item in result.candidates],"top_three":[asdict(item) for item in result.candidates[:3]]}
        except Exception as exc:return failure(exc)

    @app.get("/api/v1/runs/{run_id}")
    def run_state(run_id:str):
        if runs is None:raise HTTPException(503,"当前工作台未连接设备")
        try:
            session=runs.get(run_id)
            return {"id":session.id,"task_id":session.task_id,"mode":session.mode,"status":"paused" if session.controller.paused else session.status,"result":str(session.result),"snapshot":runs.sink.snapshot(),"confirmation":session.confirmation.pending}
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
        try:
            while True:
                try:event=await asyncio.to_thread(subscriber.get,True,1)
                except Exception:
                    await websocket.send_json({"type":"heartbeat"});continue
                await websocket.send_text(json.dumps({"sequence":event.sequence,"type":event.type,"timestamp":event.timestamp,"payload":event.payload},default=str,ensure_ascii=False))
        except Exception:pass
        finally:
            runs.sink.unsubscribe(subscriber)
            if daemon and daemon.confirmation.pending:
                daemon.confirmation.cancel()
            if runs._active is not None:
                try:runs.command(runs._active,"stop")
                except Exception:pass
    @app.get("/api/v1/daemon/state")
    def daemon_state():return daemon.snapshot() if daemon else {"status":"unavailable"}

    @app.post("/api/v1/daemon/start")
    async def daemon_start(request:Request):
        if daemon is None:raise HTTPException(503,"当前工作台未连接设备")
        from ..runtime import RunMode
        body=await request.json()
        if body.get("mode")=="execute" and body.get("execute_unlock")!=body.get("profile","default"):
            raise HTTPException(400,"execute 调度必须再次输入 profile ID")
        if body.get("mode")=="execute" and body.get("execute_serial")!=config.serial:raise HTTPException(400,"execute 调度必须确认设备 serial")
        try:daemon.start(str(body.get("profile","default")),RunMode(str(body.get("mode","confirm"))));return daemon.snapshot()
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
    def index():return FileResponse(static/"index.html")
    app.mount("/static",StaticFiles(directory=static),name="static")
    return app


def run_workbench(config, *, task_id: str | None=None, port: int=0, open_browser: bool=True, context_factory=None, section: str = "editor", capture_mode: str | None = None, image_path: Path | None = None, scene_id: str | None = None) -> None:
    try:import uvicorn
    except ImportError as exc:raise RuntimeError("工作台依赖未安装，请执行 uv sync --extra workbench") from exc
    import socket
    if port==0:
        sock=socket.socket();sock.bind(("127.0.0.1",0));port=sock.getsockname()[1];sock.close()
    token=os.environ.get("SHENGSHU_WORKBENCH_TEST_TOKEN") or secrets.token_urlsafe(32)
    initial={"section":section,"capture_mode":capture_mode,"image_path":str(image_path) if image_path else None,"scene":scene_id}
    app=create_app(config,token=token,context_factory=context_factory,initial=initial)
    route=f"/?token={token}&section={section}"+(f"&task={task_id}" if task_id else "")
    url=f"http://127.0.0.1:{port}{route}"
    print(f"工作台访问地址（仅本机，请勿分享）: {url}")
    if open_browser:threading.Timer(.5,lambda:webbrowser.open(url)).start()
    uvicorn.run(app,host="127.0.0.1",port=port,log_level="warning")












