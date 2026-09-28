from __future__ import annotations

import asyncio
import base64
import copy
import difflib
import json
import hashlib
import os
import re
import secrets
import threading
import time
import uuid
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
    from ..accounts import AccountStore
    account_store=AccountStore(config.accounts_path)
    from .account_documents import AccountPlanService, _revision
    account_plan_service=AccountPlanService(config.accounts_path)
    from .scene_documents import SceneDocumentService
    scene_service=SceneDocumentService(config.scenes_path,config.tasks_path,config)
    scene_service._write_lock=service._write_lock
    scene_service._sig_cache=service._sig_cache
    from .popup_documents import PopupDocumentService
    popup_service=PopupDocumentService(config.interrupts_path,config.tasks_path,config)
    popup_service._write_lock=service._write_lock
    popup_service._sig_cache=service._sig_cache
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
    from .account_daemon import AccountDaemonManager
    account_daemon = AccountDaemonManager(config, context_factory, account_store, account_plan_service, lease) if context_factory is not None else None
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
    swipe_committed={}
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
            if device is not None:
                from ..frame import close_shared_frame_source
                close_shared_frame_source(device)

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
        return {"python":sys.version.split()[0],"opencv":cv2.__version__,"adb":config.adb_path,"serial":config.serial,"screen":{"width":config.width,"height":config.height},"frame_source":config.frame_source,"touch_source":config.touch_source,"allow_runtime_fallback":config.allow_runtime_fallback,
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
            if device is not None:
                from ..frame import close_shared_frame_source
                close_shared_frame_source(device)
            device=candidate
            swipe_tests.device=candidate
            swipe_captures.clear()
            config=replace(config,serial=item[2]);app.state.config=config
            context_factory=lambda mode=RunMode.CONFIRM:_context(config,device,mode)
            if runs:runs.context_factory=context_factory
            if daemon:daemon.context_factory=context_factory;daemon.config=config
            if account_daemon:account_daemon.context_factory=context_factory;account_daemon.config=config
            return environment()
        except Exception as exc:return failure(exc)
        finally:lease.release("device-switch")

    @app.post("/api/v1/environment/fallback-policy")
    def fallback_policy(body:dict):
        if not isinstance(body.get("allow_fallback"), bool):
            raise HTTPException(400, detail={"message": "allow_fallback 必须为布尔值"})
        target_path = getattr(config, "config_path", None)
        if target_path is None:
            raise HTTPException(400, detail={"message": "当前配置未关联 config 文件，无法写回"})
        try:
            from .config_writer import write_fallback_policy
            write_fallback_policy(target_path, body["allow_fallback"])
        except (OSError, ValueError) as exc:
            raise HTTPException(400, detail={"message": f"写回降级策略失败: {exc}"})
        return {**environment(), "restart_required": True}

    @app.get("/api/v1/tasks")
    def tasks(): return service.list_tasks()

    @app.get("/api/v1/accounts")
    def accounts(): return {"revision": account_store.revision(), "fields": [{"key": k, **v} for k, v in account_store.field_definitions.items()], "items": [item.public(account_store.field_definitions) for item in account_store.list()]}

    @app.get("/api/v1/account-fields")
    def account_fields(): return {"revision": account_store.revision(), "items": [{"key": k, **v} for k, v in account_store.field_definitions.items()]}

    @app.post("/api/v1/account-fields")
    async def create_account_field(request: Request):
        try:
            body = await request.json()
            if str(body.get("source_revision", "")) != account_store.revision(): raise ConflictError("账号字段已修改，请刷新后重试")
            item = account_store.save_field(body); return {"item": item, "revision": account_store.revision()}
        except Exception as exc: return failure(exc)

    @app.put("/api/v1/account-fields/{field_key}")
    async def update_account_field(field_key: str, request: Request):
        try:
            body = await request.json()
            if str(body.get("source_revision", "")) != account_store.revision(): raise ConflictError("账号字段已修改，请刷新后重试")
            item = account_store.save_field(body, field_key); return {"item": item, "revision": account_store.revision()}
        except Exception as exc: return failure(exc)

    @app.delete("/api/v1/account-fields/{field_key}")
    async def delete_account_field(field_key: str, request: Request):
        try:
            body = await request.json()
            if str(body.get("source_revision", "")) != account_store.revision(): raise ConflictError("账号字段已修改，请刷新后重试")
            references = []
            if config.account_lifecycle_path.exists():
                from ..orchestration.account_config import lifecycle_field_references, parse_account_lifecycle
                raw=yaml.safe_load(config.account_lifecycle_path.read_text(encoding="utf-8")) or {}
                for key,node,parameter in lifecycle_field_references(parse_account_lifecycle(raw,validate_runtime=False)):
                    if key==field_key:references.append(f"切号工作流 {node}.{parameter}")
            from ..orchestration.account_config import account_fields_in
            for plan in account_plan_service.list():
                if field_key in account_fields_in(plan.get("profile") or {}):references.append(f"账号方案 {plan.get('account_id')}/{plan.get('id')}")
            if references: raise ConflictError("字段仍被引用: " + ", ".join(references))
            account_store.remove_field(field_key); return {"ok": True, "revision": account_store.revision()}
        except Exception as exc: return failure(exc)

    @app.post("/api/v1/accounts")
    async def create_account(request: Request):
        try:
            body = await request.json()
            if str(body.pop("source_revision", "")) != account_store.revision(): raise ConflictError("账号池已修改，请刷新后重试")
            item = account_store.save(body)
            return {**item.public(account_store.field_definitions), "revision": account_store.revision()}
        except Exception as exc:
            return failure(exc)

    @app.put("/api/v1/accounts/{account_id}")
    async def update_account(account_id: str, request: Request):
        try:
            body = await request.json()
            if str(body.pop("source_revision", "")) != account_store.revision(): raise ConflictError("账号池已修改，请刷新后重试")
            item = account_store.save(body, account_id)
            return {**item.public(account_store.field_definitions), "revision": account_store.revision()}
        except Exception as exc:
            return failure(exc)

    @app.delete("/api/v1/accounts/{account_id}")
    async def delete_account(account_id: str, request: Request):
        try:
            body = await request.json()
            if str(body.get("source_revision", "")) != account_store.revision(): raise ConflictError("账号池已修改，请刷新后重试")
            if account_daemon and account_daemon.thread and account_daemon.thread.is_alive() and account_daemon.scheduler and account_daemon.scheduler.snapshot().get("current_account") == account_id: raise ConflictError("活动账号不能删除")
            account_store.remove(account_id)
            return {"ok": True, "revision": account_store.revision()}
        except Exception as exc:
            return failure(exc)

    @app.get("/api/v1/accounts/{account_id}/plans")
    def account_plans(account_id: str):
        try:
            if not any(item.id == account_id for item in account_store.list()): raise FileNotFoundError("账号不存在")
            plans = account_plan_service.list(account_id)
            global_profiles = automation_service.load()["raw"].get("profiles") or {}
            plans += [{"id": key, "name": (value or {}).get("name", key), "scope": "global", "profile": value}
                      for key, value in global_profiles.items() if not any(item.get("id") == key for item in plans)]
            return {"revision": account_plan_service.load()["revision"], "items": plans}
        except Exception as exc: return failure(exc)

    @app.get("/api/v1/plan-templates")
    def plan_templates():
        document = automation_service.load()
        return {"revision": document["revision"], "source": "config/automation.yaml → profiles",
                "items": [{"id": key, "name": (value or {}).get("name", key)}
                          for key, value in (document["raw"].get("profiles") or {}).items()]}

    @app.post("/api/v1/accounts/{account_id}/plans")
    async def create_account_plan(account_id: str, request: Request):
        try:
            if not any(item.id == account_id for item in account_store.list()): raise FileNotFoundError("账号不存在")
            body = await request.json()
            profile = body.get("profile") if isinstance(body.get("profile"), dict) else {"mode": "once", "routine": [], "scheduled": [], "random": [], "round_sequence": [], "enabled_interrupts": [], "interrupt_inputs": {}}
            plan = {"id": "account-" + uuid.uuid4().hex[:12], "name": str(body.get("name", "新账号方案")).strip() or "新账号方案",
                    "scope": "account", "account_id": account_id, "profile": profile,
                    "fixed_rounds": int(body.get("fixed_rounds", 1)), "enabled": False}
            return account_plan_service.save(plan)
        except Exception as exc: return failure(exc)

    @app.post("/api/v1/accounts/{account_id}/plans/copy")
    async def copy_account_plan(account_id: str, request: Request):
        try:
            if not any(item.id == account_id for item in account_store.list()): raise FileNotFoundError("账号不存在")
            body = await request.json(); profile_id = str(body.get("profile_id", ""))
            source = (automation_service.load()["raw"].get("profiles") or {}).get(profile_id)
            if not isinstance(source, dict): raise ValueError("全局方案不存在")
            result = account_plan_service.copy_global(account_id, {"id": profile_id, "name": source.get("name", profile_id), "profile": source}, str(body.get("name", "")), int(body.get("fixed_rounds", 1)))
            return result
        except Exception as exc: return failure(exc)

    @app.post("/api/v1/accounts/plans/bulk-copy")
    async def bulk_copy_account_plans(request: Request):
        try:
            body = await request.json(); account_ids = [str(x) for x in body.get("account_ids") or []]
            if not account_ids: raise ValueError("至少选择一个账号")
            source_id = str(body.get("profile_id", "")); source = (automation_service.load()["raw"].get("profiles") or {}).get(source_id)
            if not isinstance(source, dict): raise ValueError("全局方案不存在")
            return account_plan_service.bulk_copy_global(account_ids, {"id": source_id, "name": source.get("name", source_id), "profile": source}, str(body.get("name", "")), int(body.get("fixed_rounds", 1)))
        except Exception as exc: return failure(exc)

    @app.get("/api/v1/accounts/plans/common")
    def common_account_plans(account_ids: str = ""):
        try:
            ids = [x for x in account_ids.split(",") if x]
            known={item.id for item in account_store.list()};missing_accounts=[x for x in ids if x not in known]
            if missing_accounts:raise ValueError("账号不存在: "+", ".join(missing_accounts))
            plans = account_plan_service.list(); global_profiles=automation_service.load()["raw"].get("profiles") or {};sources=sorted({str(p.get("source_id")) for p in plans if p.get("account_id") in ids and p.get("source_id")})
            items=[]
            for source_id in sources:
                covered=[account_id for account_id in ids if any(p.get("account_id")==account_id and str(p.get("source_id"))==source_id for p in plans)]
                items.append({"source_id":source_id,"name":(global_profiles.get(source_id) or {}).get("name") or next((p.get("name",source_id) for p in plans if str(p.get("source_id"))==source_id),source_id),"coverage":len(covered),"account_ids":covered,"missing_account_ids":[x for x in ids if x not in covered]})
            return {"items":items,"revision":account_plan_service.load()["revision"]}
        except Exception as exc: return failure(exc)

    @app.post("/api/v1/accounts/plans/bulk-enable")
    async def bulk_enable_account_plans(request: Request):
        try:
            body = await request.json(); ids = [str(x) for x in body.get("account_ids") or []]; source_id = str(body.get("source_id", ""))
            if not source_id:raise ValueError("必须选择共有方案")
            known={item.id for item in account_store.list()};missing=[x for x in ids if x not in known]
            if missing:raise ValueError("账号不存在: "+", ".join(missing))
            current = account_plan_service.load()
            if str(body.get("source_revision", "")) != current["revision"]: raise ConflictError("账号方案已修改，请刷新后重试")
            return account_plan_service.bulk_enable(ids, source_id)
        except Exception as exc: return failure(exc)

    @app.post("/api/v1/accounts/plans/bulk-sync")
    async def bulk_sync_account_plans(request: Request):
        try:
            body = await request.json(); source = account_plan_service.get(str(body.get("source_account_id", "")), str(body.get("source_plan_id", "")))
            targets = [str(x) for x in body.get("account_ids") or []]
            return account_plan_service.bulk_sync(targets, source, int(body.get("fixed_rounds", source.get("fixed_rounds", 1))))
        except Exception as exc: return failure(exc)

    @app.put("/api/v1/accounts/{account_id}/plans/{plan_id}")
    async def save_account_plan(account_id: str, plan_id: str, request: Request):
        try:
            body = await request.json(); current=account_plan_service.load()
            if str(body.get("source_revision", "")) != current["revision"]: raise ConflictError("账号方案已修改，请刷新后重试")
            plan=account_plan_service.get(account_id,plan_id)
            for key in ("name","enabled","fixed_rounds"):
                if key in body:plan[key]=body[key]
            return account_plan_service.save(plan)
        except Exception as exc: return failure(exc)

    @app.delete("/api/v1/accounts/{account_id}/plans/{plan_id}")
    async def delete_account_plan(account_id: str, plan_id: str, request: Request):
        try:
            body=await request.json();current=account_plan_service.load()
            if str(body.get("source_revision", "")) != current["revision"]:raise ConflictError("账号方案已修改，请刷新后重试")
            return account_plan_service.delete(account_id, plan_id)
        except Exception as exc: return failure(exc)

    @app.get("/api/v1/accounts/{account_id}/plans/{plan_id}/editor")
    def account_plan_editor(account_id: str, plan_id: str):
        plan = account_plan_service.get(account_id, plan_id)
        raw = {"schema_version": 2, "profiles": {plan_id: copy.deepcopy(plan.get("profile") or {})}}
        text = yaml.safe_dump(raw, allow_unicode=True, sort_keys=False)
        return {"revision": account_plan_service.load()["revision"], "yaml_text": text, "raw": raw}

    @app.post("/api/v1/accounts/{account_id}/plans/{plan_id}/editor/preview")
    async def preview_account_plan_editor(account_id: str, plan_id: str, request: Request):
        try:
            current = account_plan_service.load(); body = await request.json()
            if str(body.get("source_revision", "")) != current["revision"]: raise ConflictError("账号方案已被修改，请重新加载")
            proposed = yaml.safe_load(str(body.get("yaml_text", ""))) or {}
            profile = (proposed.get("profiles") or {}).get(plan_id)
            if proposed.get("schema_version") != 2 or not isinstance(profile, dict): raise ValueError("账号方案编辑内容无效")
            from ..orchestration.config import parse_automation_config
            parse_automation_config(proposed)
            account_plan_service.get(account_id, plan_id)
            text = yaml.safe_dump({"schema_version": 2, "profiles": {plan_id: profile}}, allow_unicode=True, sort_keys=False)
            token = secrets.token_urlsafe(24)
            app.state.task_previews[token] = (time.monotonic(), "account-plan:" + account_id + ":" + plan_id, current["revision"], text)
            return {"revision": current["revision"], "yaml_text": text, "raw": yaml.safe_load(text), "preview_token": token}
        except Exception as exc: return failure(exc)

    @app.put("/api/v1/accounts/{account_id}/plans/{plan_id}/editor")
    async def save_account_plan_editor(account_id: str, plan_id: str, request: Request):
        try:
            body = await request.json(); current = account_plan_service.load(); text = str(body.get("yaml_text", ""))
            item = app.state.task_previews.pop(str(body.get("preview_token", "")), None)
            expected = ("account-plan:" + account_id + ":" + plan_id, str(body.get("source_revision", "")), text)
            if body.get("confirmed") is not True or item is None or time.monotonic() - item[0] > 600 or item[1:] != expected:
                raise HTTPException(409, "账号方案预览已失效")
            if current["revision"] != expected[1]: raise ConflictError("账号方案已被修改，请重新加载")
            proposed = yaml.safe_load(text) or {}; profile = (proposed.get("profiles") or {}).get(plan_id)
            plan = account_plan_service.get(account_id, plan_id); plan["profile"] = profile
            if isinstance(profile.get("name"), str) and profile["name"].strip(): plan["name"] = profile["name"].strip()
            account_plan_service.save(plan)
            return account_plan_editor(account_id, plan_id)
        except Exception as exc: return failure(exc)

    @app.get("/api/v1/account-lifecycle")
    def account_lifecycle():
        text = config.account_lifecycle_path.read_text(encoding="utf-8") if config.account_lifecycle_path.exists() else ""
        return {"revision": _revision(text), "yaml_text": text, "raw": yaml.safe_load(text) if text else {"schema_version": 1}}

    @app.post("/api/v1/account-lifecycle/preview")
    async def preview_account_lifecycle(request: Request):
        body = await request.json(); text = str(body.get("yaml_text", "")); from ..orchestration.account_config import parse_account_lifecycle
        raw=yaml.safe_load(text) or {}; parsed=parse_account_lifecycle(raw,validate_runtime=False); issues=[]
        try: parse_account_lifecycle(raw)
        except ValueError as exc: issues.append({"code":"runtime-safety","severity":"error","message":str(exc)})
        if parsed.schema_version==2:
            catalog={(item.get('task'),item.get('workflow')):item for item in service.workflow_catalog() if item.get('workflow')}
            from ..orchestration.interrupts import load_interrupts
            popup_ids=set(load_interrupts(config.interrupts_path))
            definitions=account_store.field_definitions
            for node_id,node in parsed.graph['nodes'].items():
                if node.get('kind') not in {'workflow','identity-gate','safe-exit'}:continue
                for popup_id in node.get('interrupts') or []:
                    if popup_id not in popup_ids:issues.append({"code":"missing-popup","severity":"error","node_id":node_id,"message":f"节点 {node.get('label') or node_id} 选择的弹窗不存在: {popup_id}"})
                item=catalog.get((node.get('task'),node.get('workflow')))
                if not item:
                    issues.append({"code":"missing-workflow","severity":"error","node_id":node_id,"message":f"节点 {node.get('label') or node_id} 绑定的 Task/Workflow 不存在"});continue
                interface=item.get('interface')
                if not interface:
                    issues.append({"code":"missing-interface","severity":"error","node_id":node_id,"message":f"节点 {node.get('label') or node_id} 的 Workflow 未声明 interface"});continue
                inputs=node.get('inputs') or {}
                for name,mapping in inputs.items():
                    spec=(interface.get('inputs') or {}).get(name)
                    if spec is None:
                        issues.append({"code":"stale-input","severity":"error","node_id":node_id,"parameter":name,"message":f"节点 {node.get('label') or node_id} 输入参数已失效: {name}"});continue
                    if isinstance(mapping,dict) and 'account_field' in mapping:
                        field=definitions.get(str(mapping['account_field']))
                        if not field:issues.append({"code":"missing-field","severity":"error","node_id":node_id,"parameter":name,"message":f"节点 {node.get('label') or node_id} 引用了不存在的账号字段: {mapping['account_field']}"});continue
                        if field.get('type')!=spec.get('type') and not (field.get('type')=='integer' and spec.get('type')=='float'):issues.append({"code":"type-mismatch","severity":"error","node_id":node_id,"parameter":name,"message":f"节点 {node.get('label') or node_id} 参数 {name} 与账号字段类型不兼容"})
                    elif isinstance(mapping,dict) and 'literal' in mapping:
                        try:
                            from ..orchestration.account_config import _validate_literal
                            _validate_literal(mapping['literal'],spec.get('type'),name)
                        except ValueError as exc:issues.append({"code":"literal-type","severity":"error","node_id":node_id,"parameter":name,"message":str(exc)})
                missing=set((interface.get('inputs') or {}))-set(inputs)
                missing={name for name in missing if (interface.get('inputs') or {})[name].get('required',True) and 'default' not in (interface.get('inputs') or {})[name]}
                for name in sorted(missing):issues.append({"code":"missing-input","severity":"error","node_id":node_id,"parameter":name,"message":f"节点缺少必填输入参数: {name}"})
                output=node.get('output')
                if output:
                    spec=(interface.get('outputs') or {}).get(output)
                    if not spec:issues.append({"code":"missing-output","severity":"error","node_id":node_id,"message":f"节点 {node.get('label') or node_id} 路由输出不存在: {output}"})
                    elif node.get('kind')=='identity-gate' and spec.get('type')!='boolean':issues.append({"code":"identity-output-type","severity":"error","node_id":node_id,"message":f"身份核验节点 {node.get('label') or node_id} 必须选择 boolean 输出"})
                    elif spec.get('type')!='boolean' and 'default' not in (node.get('routes') or {}):issues.append({"code":"missing-default-route","severity":"error","node_id":node_id,"message":f"非布尔输出节点 {node.get('label') or node_id} 必须配置其他结果默认去向"})
        current_text=config.account_lifecycle_path.read_text(encoding="utf-8") if config.account_lifecycle_path.exists() else ""
        diff="".join(difflib.unified_diff(current_text.splitlines(True),text.splitlines(True),fromfile="saved",tofile="proposed"))
        revision = _revision(text); token = secrets.token_urlsafe(24)
        app.state.task_previews[token] = (time.monotonic(), "account-lifecycle", revision, text)
        return {"revision": revision, "yaml_text": text, "raw": yaml.safe_load(text), "preview_token": token,"runnable":not issues,"issues":issues,"diff":diff}

    @app.put("/api/v1/account-lifecycle")
    async def save_account_lifecycle(request: Request):
        body = await request.json(); text = str(body.get("yaml_text", "")); from ..orchestration.account_config import parse_account_lifecycle
        parse_account_lifecycle(yaml.safe_load(text) or {},validate_runtime=False)
        current = config.account_lifecycle_path.read_text(encoding="utf-8") if config.account_lifecycle_path.exists() else ""
        item = app.state.task_previews.pop(str(body.get("preview_token", "")), None)
        if body.get("confirmed") is not True or item is None or time.monotonic() - item[0] > 600 or item[1:] != ("account-lifecycle", _revision(text), text): raise HTTPException(409, "账号生命周期预览已失效")
        if _revision(current) != str(body.get("source_revision", "")): raise HTTPException(409, "账号生命周期配置已修改")
        config.account_lifecycle_path.parent.mkdir(parents=True, exist_ok=True); config.account_lifecycle_path.write_text(text, encoding="utf-8")
        return account_lifecycle()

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
            kind='scene' if documents is scene_service else 'popup' if documents is popup_service else 'task'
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
                    recipes.append({"id":recipe_id,"file":path.relative_to(root).as_posix(),"ocr":{key:value for key,value in ocr.items() if key not in {"id","type"}},"regex":regex_data,"variables":variables,"search_region":recipe.get("search_region")})
            managed=asset_service.list(kind,task_id)
            return {"templates":doc.raw.get("templates") or {},"images":images,"ocr_recipes":recipes,**managed}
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
    def workflows():
        output=[{**item,'document_kind':'task'} for item in service.workflow_catalog()]
        for kind,documents,entries in (('scene',scene_service,scene_service.list_scenes()),('popup',popup_service,popup_service.list_popups())):
            for entry in entries:
                try:
                    definition=documents._cached_definition(documents._root(entry['id'])/documents.filename)
                    output.extend({'document_kind':kind,'task':entry['id'],'task_name':entry.get('name') or entry['id'],'workflow':name,'interface':workflow.interface} for name,workflow in definition.workflows.items())
                except (ValueError,OSError) as exc:output.append({'document_kind':kind,'task':entry['id'],'error':str(exc)})
        return output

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
            service._sig_cache.invalidate()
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
                documents._workflow_library({task.id:task,(documents.kind,task_id):task}).validate(task)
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
    def runtime_screen(body, needs_lossless=False):
        """测试即运行：取工作流同一共享帧源当前帧；上传图仍用原图。

        needs_lossless=True（配方启用窄容差 color_filter）时走无损 screencap，
        与运行时 OCR 节点的取帧选择一致。
        """
        if body.get("image"):
            return capture_screen(body)
        from ..frame import get_shared_frame_source
        frame_source = get_shared_frame_source(device, config=config)
        if needs_lossless:
            return frame_source.capture_lossless().screen
        return frame_source.capture().screen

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
            if len(swipe_previews)>=16:swipe_previews.pop(next(iter(swipe_previews)))
            # 额外固化“已测试证据”快照，commit 重算时复用，避免测试会话窗口(约10分钟)过期连锁
            swipe_previews[key]=(time.monotonic(),kind,document_id,body,result['revision'],result['raw'].get('test'))
            return {**result,'preview_token':key}

    @app.post('/api/v1/swipe-assets/{kind}/{document_id}/commit')
    async def commit_swipe(kind:str,document_id:str,request:Request):
        body=await request.json()
        if body.get('confirmed') is not True:raise ValueError('请确认保存预览')
        token_value=str(body.get('preview_token',''))
        saved=swipe_previews.pop(token_value,None)
        with asset_service.lock:
            repeat=False
            if saved is None:
                # 幂等兜底：同一 token 在成功提交后的短时间内重复到达（双击/网络重发）
                committed=swipe_committed.get(token_value)
                if committed is not None and committed[1:3]==(kind,document_id) and time.monotonic()-committed[0]<=300 and asset_service.fingerprint()==committed[4]:
                    repeat=True
                else:
                    raise ConflictError('保存预览已过期，请重新预览')
            elif saved[1:3]!=(kind,document_id) or time.monotonic()-saved[0]>1800:
                raise ConflictError('保存预览已过期，请重新预览')
            if repeat:
                return asset_service.list(kind,document_id)
            if asset_service.fingerprint()!=saved[4]:raise ConflictError('素材或引用已变化，请重新预览')
            evidence_snapshot=saved[5] if len(saved)>5 else None
            if evidence_snapshot is not None:
                original_evidence=swipe_tests.evidence
                swipe_tests.evidence=lambda *args,**kwargs:evidence_snapshot
                try:
                    _,updates=capture_preset(asset_service,kind,document_id,saved[3],swipe_tests)
                finally:
                    swipe_tests.evidence=original_evidence
            else:
                _,updates=capture_preset(asset_service,kind,document_id,saved[3],swipe_tests)
            asset_service.write(kind,document_id,updates)
            if len(swipe_committed)>=16:swipe_committed.pop(next(iter(swipe_committed)))
            swipe_committed[token_value]=(time.monotonic(),kind,document_id,None,asset_service.fingerprint())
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
                cap=OcrRegionCapture(str(data["recipe_id"]),tuple(data["region"]),float(data.get("minimum_confidence",.8)),data.get("preprocess") or {},pattern,data.get("defaults") or {},str(data.get("sample_text","")),float(data.get("sample_confidence",0)),bool(data.get("sample_matched",False)),data.get("sample_groups") or {},str(data.get("task_name","")),tuple(data["search_region"]) if data.get("search_region") else None)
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

    @app.post("/api/v1/capture/ocr-search-test")
    def ocr_search_test(body:dict):
        import re as _re
        from ..geometry import PixelRegion
        try:
            preprocess=body.get("preprocess") or {}
            needs_lossless=bool(((preprocess.get('color_filter') or {}).get('enabled')))
            screen=runtime_screen(body,needs_lossless)
            raw_region=body.get("region")
            if raw_region is None:
                region=None
            else:
                x1,y1,x2,y2=map(int,raw_region)
                if not (0<=x1<x2<=config.width and 0<=y1<y2<=config.height):
                    raise ValueError("搜索区域越界或为空")
                region=PixelRegion(x1,y1,x2-x1,y2-y1)
            minimum=float(body.get("minimum_confidence",.8))
            pattern=body.get("pattern","")
            if not isinstance(pattern,str):raise ValueError("Python 正则必须是字符串")
            with ocr_lock:
                boxes=ocr_service.detect_boxes(screen,region,preprocess,minimum)
            box_data=[{"bounds":list(b.bounds),"text":b.text,"confidence":b.confidence} for b in boxes]
            hits=[]
            if pattern.strip():
                for b in boxes:
                    m=_re.search(pattern,b.text)
                    if m:hits.append({"bounds":list(b.bounds),"text":b.text,"confidence":b.confidence,"groups":m.groupdict()})
            annotated=screen.copy()
            for b in boxes:
                bx1,by1,bx2,by2=b.bounds
                cv2.rectangle(annotated,(bx1,by1),(bx2-1,by2-1),(160,160,160),2)
            for h in hits:
                hx1,hy1,hx2,hy2=h["bounds"]
                cv2.rectangle(annotated,(hx1,hy1),(hx2-1,hy2-1),(0,176,80),3)
            ok,encoded=cv2.imencode('.png',annotated)
            return {"matched":bool(hits),"boxes":box_data,"hits":hits,
                    "count":len(boxes),"hit_count":len(hits),
                    "screen":('data:image/png;base64,'+base64.b64encode(encoded).decode()) if ok else None}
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
            service._sig_cache.invalidate()
            return {'file':file,'document':{**_document(documents.load(owner)),'kind':kind}}
    @app.post("/api/v1/recognize")
    async def recognize(request:Request):
        body=await request.json(); task_id=str(body.get("document_id") or body.get("task"))
        kind=str(body.get("document_kind","task"));target=body.get("target")
        screen=(None if (target or {}).get("type")=="ocr-recipe" else capture_screen(body))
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
            preprocess=body.get('preprocess',ocr_node.get('preprocess') or {})
            needs_lossless=bool(((preprocess.get('color_filter') or {}).get('enabled')))
            screen=runtime_screen(body, needs_lossless)
            minimum=float(body.get('threshold',ocr_node.get('minimum_confidence',.8)))
            pattern=body.get('pattern',regex_node.get('pattern','') if regex_node else '')
            if not isinstance(pattern,str):raise HTTPException(400,"Python 正则必须是字符串")
            capture_kind=('upload' if body.get('image') else ('lossless' if needs_lossless else 'frame-source'))
            from ..ocr.service import preprocess_image
            search_data=body.get('search_region',recipe.get('search_region'))
            if search_data is not None:
                # 搜索模式：在大搜索区内逐块检测，用 regex 命中目标文字块（ocr-search 语义）
                sregion=PixelRegion(**search_data);sregion.validate(config.width,config.height)
                with ocr_lock:
                    boxes=ocr_service.detect_boxes(screen,sregion,preprocess,minimum)
                hit=None
                if pattern.strip():
                    for b in boxes:
                        m=re.search(pattern,b.text)
                        if m:hit=(b,m);break
                annotated=screen.copy()
                cv2.rectangle(annotated,(sregion.x,sregion.y),(sregion.x+sregion.width-1,sregion.y+sregion.height-1),(255,165,0),3)
                for b in boxes:
                    bx1,by1,bx2,by2=b.bounds
                    cv2.rectangle(annotated,(bx1,by1),(bx2-1,by2-1),(160,160,160),2)
                if hit:
                    hb0=hit[0]
                    cv2.rectangle(annotated,(hb0.bounds[0],hb0.bounds[1]),(hb0.bounds[2]-1,hb0.bounds[3]-1),(0,176,80),3)
                ok,encoded=cv2.imencode('.png',annotated)
                hb=hit[0] if hit else None;hm=hit[1] if hit else None
                scrop=screen[sregion.y:sregion.y+sregion.height,sregion.x:sregion.x+sregion.width]
                return {'ocr':{'text':hb.text if hb else '','confidence':hb.confidence if hb else 0.0,'accepted':bool(hit),'regex_configured':bool(pattern.strip()),'matched':hit is not None,'groups':hm.groupdict() if hm else {}},
                        'screen':('data:image/png;base64,'+base64.b64encode(encoded).decode()) if ok else None,
                        'region':{'x':sregion.x,'y':sregion.y,'width':sregion.width,'height':sregion.height},
                        'crop':image_url(scrop),'processed':None,'capture':capture_kind}
            # 固定区模式：在小识别区做普通 OCR 后 regex
            region_data=body.get('region',ocr_node.get('region') or {'x':0,'y':0,'width':config.width,'height':config.height})
            region=PixelRegion(**region_data);region.validate(config.width,config.height)
            result=ocr_service.recognize(screen,region,preprocess)
            match=re.search(pattern,result.text) if pattern.strip() else None
            crop=screen[region.y:region.y+region.height,region.x:region.x+region.width]
            annotated=screen.copy();cv2.rectangle(annotated,(region.x,region.y),(region.x+region.width-1,region.y+region.height-1),(0,165,255),3)
            ok,encoded=cv2.imencode('.png',annotated)
            return {'ocr':{'text':result.text,'confidence':result.confidence,'accepted':result.confidence>=minimum,'regex_configured':bool(pattern.strip()),'matched':match is not None,'groups':match.groupdict() if match else {}},'screen':('data:image/png;base64,'+base64.b64encode(encoded).decode()) if ok else None,'region':{'x':region.x,'y':region.y,'width':region.width,'height':region.height},'crop':image_url(crop),'processed':image_url(preprocess_image(crop,preprocess)),'capture':capture_kind}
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

    @app.post("/api/v1/account-lifecycle/runs")
    async def start_lifecycle_debug(request:Request):
        """Run one lifecycle node or the complete lifecycle graph with the existing lease."""
        if runs is None: raise HTTPException(503,"当前工作台未连接设备")
        body=await request.json(); mode=str(body.get("mode","node"))
        if mode not in {"node","rehearsal"}: raise HTTPException(400,"调试模式必须为 node 或 rehearsal")
        action_breakpoints=body.get("action_breakpoints") or []
        if not isinstance(action_breakpoints,list) or any(not isinstance(item,str) or not item.strip() for item in action_breakpoints):raise HTTPException(400,"action_breakpoints 必须是节点 ID 字符串数组")
        action_breakpoints={item.strip() for item in action_breakpoints}
        task=str(body.get("task_id") or body.get("task") or ""); workflow=str(body.get("workflow") or "main")
        try:
            from ..orchestration.account_config import LifecycleBinding,account_fields_in,account_inputs,parse_account_lifecycle,validate_binding_inputs
            requested=body.get('account_ids')
            if requested is not None and (not isinstance(requested,list) or any(not isinstance(item,str) or not item for item in requested)):raise ValueError('account_ids 必须是非空账号字符串数组')
            account_id=str(body.get('account_id') or '')
            requested=list(requested) if requested is not None else ([account_id] if account_id else [])
            if account_id and body.get('account_ids') is not None and requested!=[account_id]:raise ValueError('account_id 与 account_ids 内容不一致')
            if not requested:raise ValueError('请选择至少一个测试账号')
            if len(requested)!=len(set(requested)):raise ValueError('测试账号不能重复')
            pool=account_store.list();known={account.id:account for account in pool};unknown=[item for item in requested if item not in known]
            if unknown:raise ValueError('测试账号不存在: '+', '.join(unknown))
            selected_accounts=[account for account in pool if account.id in set(requested)]
            disabled=[account.name for account in selected_accounts if not account.enabled]
            if disabled:raise ValueError('测试账号未启用: '+', '.join(disabled))
            if mode=='node' and len(selected_accounts)!=1:raise ValueError('单节点调试只能选择一个账号')
            account_id=selected_accounts[0].id
            include_plan=body.get('include_plan',False)
            if type(include_plan) is not bool:raise ValueError('include_plan 必须为 boolean')
            if mode=='node' and include_plan:raise ValueError('单节点调试不能执行账号方案')
            account_failure_policy=str(body.get('account_failure_policy') or 'stop-all')
            if account_failure_policy not in {'stop-all','continue-after-safe-exit'}:raise ValueError('account_failure_policy 必须为 stop-all 或 continue-after-safe-exit')
            if mode=='node' and account_failure_policy!='stop-all':raise ValueError('单节点调试不能配置账号失败策略')
            plan_rounds=body.get('plan_rounds',1)
            if type(plan_rounds) is not int or isinstance(plan_rounds,bool) or not 1<=plan_rounds<=100:raise ValueError('plan_rounds 必须是 1 到 100 的整数')
            run_mode=str(body.get('run_mode') or 'dry-run')
            if run_mode not in {'dry-run','confirm','execute'}:raise ValueError('run_mode 必须为 dry-run、confirm 或 execute')
            if run_mode=='execute' and (body.get('execute_unlock')!='MULTI-ACCOUNT' or body.get('execute_serial')!=config.serial):raise ValueError('execute 需要输入 MULTI-ACCOUNT 并确认当前设备 serial')
            preview_token=str(body.get('preview_token') or '')
            if not preview_token:raise ValueError('调试必须使用生命周期预览令牌')
            preview=app.state.task_previews.get(preview_token)
            if not preview or time.monotonic()-preview[0]>600 or preview[1]!='account-lifecycle':raise ValueError('生命周期预览令牌已失效')
            draft=parse_account_lifecycle(yaml.safe_load(preview[3]) or {},validate_runtime=False)
            if mode=='rehearsal':
                lifecycle=parse_account_lifecycle(yaml.safe_load(preview[3]) or {})
                if lifecycle.schema_version!=2:raise ValueError('完整演练需要 schema v2 生命周期图')
                # Rehearsal must validate every reachable workflow before any device work starts.
                library=__import__('shengshu_bot.workflow.library',fromlist=['WorkflowLibrary']).WorkflowLibrary.from_config(config)
                popup_definitions=__import__('shengshu_bot.orchestration.interrupts',fromlist=['load_interrupts']).load_interrupts(config.interrupts_path);selected_popup_ids=set()
                required=set(); bindings=[]; reachable=set(); pending=[lifecycle.graph.get('entry') or lifecycle.graph.get('entry_node')]
                while pending:
                    node_id=pending.pop()
                    if not node_id or node_id in reachable:continue
                    reachable.add(node_id)
                    pending.extend((lifecycle.graph.get('nodes',{}).get(node_id,{}).get('routes') or {}).values())
                for node_id,node in lifecycle.graph.get('nodes',{}).items():
                    if node_id not in reachable:continue
                    if node.get('kind',node.get('type')) not in {'workflow','identity-gate','safe-exit'}:continue
                    binding=LifecycleBinding(str(node.get('task') or ''),str(node.get('workflow') or ''),node.get('inputs') or {},node.get('output'),tuple(node.get('interrupts') or ()))
                    task_def=library.resolve(binding.task);library.validate(task_def,binding.workflow)
                    for popup_id in binding.interrupts:
                        if popup_id not in popup_definitions:raise ValueError(f'选择的弹窗不存在: {popup_id}')
                        selected_popup_ids.add(popup_id)
                        popup=popup_definitions[popup_id];library.validate(popup.handler or library.resolve(popup.task),popup.workflow)
                    signature=(task_def.workflows[binding.workflow].interface or {}).get('inputs',{})
                    validate_binding_inputs(binding,signature,account_store.field_definitions)
                    bindings.append(binding)
                    for value in binding.inputs.values():
                        if isinstance(value,dict) and 'account_field' in value:required.add(str(value['account_field']))
                        elif isinstance(value,str) and value.startswith('account.'):
                            alias=value.removeprefix('account.');required.add({'username':'login_name','password':'login_password','uuid':'account_uuid','server':'server'}.get(alias[7:] if alias.startswith('fields.') else alias,alias))
                from ..orchestration.config import enabled_entries,enabled_profile_data,parse_automation_config,validate_complete_when
                from ..workflow.parameters import main_arguments
                plans=account_plan_service.list();targets=[];sensitive=[];account_errors=[]
                for account in selected_accounts:
                    account_required=set(required);plan=None;errors=[]
                    if include_plan:
                        enabled=[item for item in plans if item.get('account_id')==account.id and item.get('enabled')]
                        if len(enabled)!=1:errors.append('必须恰好启用一份账号方案')
                        else:
                            plan=enabled[0];profile_raw=enabled_profile_data(plan.get('profile') or {});account_required|=account_fields_in(profile_raw)
                            try:
                                profile=parse_automation_config({'schema_version':2,'profiles':{plan['id']:profile_raw}}).profiles[plan['id']]
                                for entry in enabled_entries(profile):
                                    task_def=library.resolve(entry.task);library.validate(task_def);main_arguments(task_def,entry.inputs);validate_complete_when(task_def,entry.complete_when)
                                    if hasattr(entry,'anchor_template') and entry.anchor_template not in task_def.templates:raise ValueError(f'随机任务 {entry.task} 引用未知入口模板: {entry.anchor_template}')
                                selected_popups=set(profile.enabled_interrupts)
                                for entry in enabled_entries(profile):selected_popups.update(profile.interrupts_for(entry))
                                for popup_id in selected_popups:
                                    if popup_id not in popup_definitions:raise ValueError(f'选择的弹窗不存在: {popup_id}')
                                    selected_popup_ids.add(popup_id)
                                    popup=popup_definitions[popup_id];library.validate(popup.handler or library.resolve(popup.task),popup.workflow)
                            except Exception as exc:errors.append(f'账号方案不可运行: {exc}')
                    try:
                        credentials=account_store.credentials(account.id,account_required)
                        missing=[key for key in account_required if credentials.get(key) in (None,'')]
                        if missing:errors.append('缺少账号字段: '+', '.join(sorted(missing)))
                    except Exception as exc:credentials={};errors.append(str(exc))
                    if errors:account_errors.append(f'{account.name}: '+ '；'.join(errors))
                    targets.append({'account_id':account.id,'account_name':account.name,'credentials':credentials,'plan':plan})
                    sensitive.extend(value for key,value in credentials.items() if account_store.field_definitions.get(key,{}).get('secret'))
                if account_errors:raise ValueError('完整流程调试预检未通过: '+'；'.join(account_errors))
                node_ids=set(lifecycle.graph.get('nodes',{}));breakpoints={str(node) for node in (body.get('breakpoints') or []) if str(node) in node_ids}
                session=runs.start_lifecycle(lifecycle.graph,targets,include_plan=include_plan,plan_rounds=plan_rounds,account_failure_policy=account_failure_policy,mode=run_mode,sensitive_values=sensitive,breakpoints=breakpoints,action_breakpoints=action_breakpoints,library=library,definitions=popup_definitions,popup_ids=selected_popup_ids)
            else:
                node_id=str(body.get('node_id') or '')
                if not node_id:raise ValueError('单节点调试必须选择生命周期节点')
                node=draft.graph.get('nodes',{}).get(node_id)
                if not isinstance(node,dict):raise ValueError('生命周期节点不存在')
                if node.get('kind',node.get('type')) not in {'workflow','identity-gate','safe-exit'}:raise ValueError('该节点不是可独立调试的 Workflow 节点')
                task=str(node.get('task') or '');workflow=str(node.get('workflow') or '')
                if not task or not workflow:raise ValueError('节点未绑定 Task 或 Workflow')
                binding=LifecycleBinding(task,workflow,node.get('inputs') or {},node.get('output'),tuple(node.get('interrupts') or ()))
                from ..workflow.library import WorkflowLibrary
                library=WorkflowLibrary.from_config(config);task_def=library.resolve(task);library.validate(task_def,workflow)
                signature=(task_def.workflows[workflow].interface or {}).get('inputs',{})
                validate_binding_inputs(binding,signature,account_store.field_definitions)
                required=set()
                for value in binding.inputs.values():
                    if isinstance(value,dict) and 'account_field' in value:required.add(str(value['account_field']))
                    elif isinstance(value,str) and value.startswith('account.'):
                        alias=value.removeprefix('account.');required.add({'username':'login_name','password':'login_password','uuid':'account_uuid','server':'server'}.get(alias[7:] if alias.startswith('fields.') else alias,alias))
                credentials=account_store.credentials(account_id,required)
                inputs=account_inputs(binding,credentials)
                # RunManager's execute guard is task-scoped; the outer lifecycle guard is the user-facing phrase.
                sensitive=[value for key,value in credentials.items() if account_store.field_definitions.get(key,{}).get('secret')]
                session=runs.start(task,run_mode,action_breakpoints,task if run_mode=='execute' else None,inputs,workflow,binding.interrupts,True,str(body.get("document_kind","task")),True,True,sensitive,{"node_id":node_id,"kind":node.get('kind',node.get('type')),"output":node.get('output'),"routes":node.get('routes') or {}})
            return {"id":session.id,"mode":mode,"status":session.status,"account_id":account_id if len(selected_accounts)==1 else None,"account_ids":[account.id for account in selected_accounts],"include_plan":include_plan,"plan_rounds":plan_rounds,"node_id":body.get("node_id")}
        except Exception as exc:return failure(exc)

    @app.post("/api/v1/recognize/scenes")
    def recognize_scenes(body:dict):
        from ..scenes import SceneLoader, SceneRecognizer
        from ..vision import VisionEngine
        try:
            catalog=SceneLoader().load(config.scenes_path)
            screen=capture_screen(body);recognizer=SceneRecognizer(VisionEngine((config.width,config.height)),catalog,ocr_service=ocr_service)
            detailed=recognizer.recognize_detailed(screen);result=detailed["observation"];selected_id=str(body.get("scene_id") or "")
            if selected_id not in catalog.scenes:raise ValueError("未知 Scene ID")
            scene=catalog.scenes[selected_id];path=tuple(reversed(catalog.ancestors(selected_id)))+(selected_id,)
            anchor_details=detailed["details"].get(selected_id,[])
            selected={"id":scene.id,"name":scene.name,"parent":scene.parent,"path":list(path),"scene_is":not result.ambiguous and result.primary == selected_id,"anchors":anchor_details}
            return {"screen":image_url(screen),"selected_scene":selected,"primary":result.primary,"ambiguous":result.ambiguous,"scene_is":selected["scene_is"],"candidates":[asdict(item) for item in result.candidates],"top_three":[asdict(item) for item in result.candidates[:3]],"diagnostics":detailed["details"]}
        except Exception as exc:return failure(exc)

    def run_payload(session):
        from .runs import _redact
        snapshot=session.snapshot or _redact(runs.sink.snapshot(),session.sensitive_values)
        trace=_redact(session.lifecycle_trace,session.sensitive_values)
        live_accounts=[]
        for item in session.account_runs:
            current=dict(item);sink=session.account_debug_sinks.get(str(item.get("account_id")))
            if sink:current["debug_snapshot"]=sink.snapshot()
            live_accounts.append(current)
        account_runs=_redact(live_accounts,session.sensitive_values)
        snapshot={**snapshot,"current_node_id":session.current_node_id,"current_route":session.current_route,"lifecycle_trace":trace,"current_account_id":session.current_account_id,"account_runs":account_runs}
        return {"id":session.id,"task_id":session.task_id,"mode":session.mode,"status":"paused" if session.controller.paused else session.status,"result":"[REDACTED]" if session.sensitive_values and session.result is not None else str(session.result),"snapshot":snapshot,"current_node_id":session.current_node_id,"current_route":session.current_route,"lifecycle_trace":trace,"account_ids":session.account_ids,"current_account_id":session.current_account_id,"account_runs":account_runs,"include_plan":session.include_plan,"plan_rounds":session.plan_rounds,"account_failure_policy":session.account_failure_policy,"documents":session.documents,"confirmation":_redact(session.confirmation.pending,session.sensitive_values)}

    @app.get("/api/v1/runs/active")
    def active_run_state():
        if runs is None:raise HTTPException(503,"当前工作台未连接设备")
        return run_payload(runs.get(runs._active)) if runs._active else {"active":False}

    @app.get("/api/v1/runs/{run_id}")
    def run_state(run_id:str):
        if runs is None:raise HTTPException(503,"当前工作台未连接设备")
        try:return run_payload(runs.get(run_id))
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
    from .runtime_health import describe_runtime
    @app.get("/api/v1/runtime/health")
    def runtime_health():
        """只读：汇总当前活跃运行时的帧源与触控后端健康/统计，不注入任何动作。"""
        runtimes=[]

        def _add(label,context):
            entry=describe_runtime(context)
            if entry:runtimes.append({"source":label,**entry})

        if account_daemon is not None and getattr(account_daemon,"thread",None) is not None and account_daemon.thread.is_alive():
            _add("account-daemon",getattr(account_daemon,"context",None))
        if daemon is not None and getattr(daemon,"_thread",None) is not None and daemon._thread.is_alive():
            _add("daemon",getattr(daemon,"_context",None))
        if runs is not None:
            for task_id,session in runs.sessions.items():
                if getattr(session,"thread",None) is not None and session.thread.is_alive():
                    _add(f"run:{task_id}",getattr(session,"context",None))
        return {"runtimes":runtimes}

    @app.get('/api/v1/automation')
    def automation_document():return automation_service.load()

    @app.get('/api/v1/interrupts')
    def interrupt_documents():
        sig=service._library_sig()
        hit=service._list_cache.get("interrupt-keys")
        if hit is not None and hit[0]==sig:
            keys=hit[1]
        else:
            from ..orchestration.interrupts import load_interrupts
            keys=list(load_interrupts(config.interrupts_path))
            service._list_cache["interrupt-keys"]=(sig,keys)
        return [{'id':key,**interrupt_service(key).load()} for key in keys]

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
        committed=interrupt_service(popup_id).commit(expected[1],expected[2])
        service._sig_cache.invalidate()
        return committed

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

    @app.get("/api/v1/account-daemon/state")
    def account_daemon_state(): return account_daemon.snapshot() if account_daemon else {"status": "unavailable", "accounts": []}

    def account_daemon_preflight_data(body):
        from ..orchestration.account_config import LifecycleBinding, account_fields_in, lifecycle_field_references, load_account_lifecycle, validate_binding_inputs
        from ..orchestration.config import enabled_entries, enabled_profile_data, parse_automation_config, validate_complete_when
        from ..orchestration.interrupts import load_interrupts
        from ..workflow.parameters import main_arguments
        from ..workflow.library import WorkflowLibrary
        account_failure_policy=str(body.get('account_failure_policy') or 'stop-all')
        if account_failure_policy not in {'stop-all','continue-after-safe-exit'}:raise ValueError('account_failure_policy 必须为 stop-all 或 continue-after-safe-exit')
        lifecycle=load_account_lifecycle(config.account_lifecycle_path);library=WorkflowLibrary.from_config(config);popups=load_interrupts(config.interrupts_path);lifecycle_errors=[]
        if lifecycle.schema_version==2:
            nodes=lifecycle.graph.get("nodes",{})
            bindings=[(node_id,node,LifecycleBinding(str(node.get("task") or ""),str(node.get("workflow") or ""),node.get("inputs") or {},node.get("output"),tuple(node.get("interrupts") or ()))) for node_id,node in nodes.items() if node.get("kind",node.get("type")) in {"workflow","identity-gate","safe-exit"}]
        else:
            bindings=[(role,{},binding) for role,binding in (("bootstrap",lifecycle.bootstrap),("login",lifecycle.login),("server",lifecycle.server),("identity",lifecycle.identity),("logout",lifecycle.logout)) if binding]
        for node_id,node,binding in bindings:
            try:
                task=library.resolve(binding.task);library.validate(task,binding.workflow);interface=task.workflows[binding.workflow].interface
                if interface is None:raise ValueError(f"{binding.task}/{binding.workflow} 未声明 interface")
                validate_binding_inputs(binding,interface.get("inputs") or {},account_store.field_definitions)
                for popup_id in binding.interrupts:
                    if popup_id not in popups:raise ValueError(f"选择的弹窗不存在: {popup_id}")
                    popup=popups[popup_id];library.validate(popup.handler or library.resolve(popup.task),popup.workflow)
                if lifecycle.schema_version==2 and binding.output:
                    output=(interface.get("outputs") or {}).get(binding.output)
                    if output is None:raise ValueError(f"路由输出不存在: {binding.output}")
                    kind=node.get("kind",node.get("type"));output_type=output.get("type")
                    if kind=="identity-gate" and output_type!="boolean":raise ValueError("身份核验输出必须为 boolean")
                    if output_type!="boolean" and "default" not in (node.get("routes") or {}):raise ValueError("非布尔输出必须配置其他结果去向")
            except Exception as exc:lifecycle_errors.append(f"切号步骤 {node.get('label') or node_id}: {exc}")
        selected=set(map(str,body.get("account_ids") or []));plans=account_plan_service.list();lifecycle_fields={field for field,_,_ in lifecycle_field_references(lifecycle)};checks=[]
        for account in account_store.list():
            if selected and account.id not in selected:continue
            errors=list(lifecycle_errors)
            if not account.enabled:errors.append("账号未启用")
            enabled=[plan for plan in plans if plan.get("account_id")==account.id and plan.get("enabled")]
            if len(enabled)!=1:errors.append("必须恰好启用一份账号方案")
            plan=enabled[0] if len(enabled)==1 else None
            rounds=(plan or {}).get("fixed_rounds",1)
            if type(rounds) is not int or not 1<=rounds<=100:errors.append("后续轮数必须是 1 到 100 的整数")
            profile_raw=(plan or {}).get("profile") or {}
            active_raw=enabled_profile_data(profile_raw)
            required=set(lifecycle_fields)|account_fields_in(active_raw)
            if plan:
                try:
                    profile=parse_automation_config({"schema_version":2,"profiles":{plan["id"]:active_raw}}).profiles[plan["id"]]
                    for entry in enabled_entries(profile):
                        task=library.resolve(entry.task);library.validate(task);main_arguments(task,entry.inputs);validate_complete_when(task,entry.complete_when)
                        if hasattr(entry,'anchor_template') and entry.anchor_template not in task.templates:raise ValueError(f'随机任务 {entry.task} 引用未知入口模板: {entry.anchor_template}')
                except Exception as exc:errors.append(f"账号方案不可运行: {exc}")
            try:
                credentials=account_store.credentials(account.id,required)
                for key in required:
                    if credentials.get(key) in (None,""):errors.append(f"缺少账号字段: {key}")
            except Exception as exc:errors.append(str(exc))
            checks.append({"account_id":account.id,"account_name":account.name,"plan_id":(plan or {}).get("id"),"ok":not errors,"errors":errors})
        if not checks:raise ValueError("没有选择可运行账号")
        return {"ok":all(item["ok"] for item in checks),"lifecycle_schema":lifecycle.schema_version,"accounts":checks,"device":config.serial}

    @app.post("/api/v1/account-daemon/preflight")
    async def account_daemon_preflight(request: Request):
        try:
            return account_daemon_preflight_data(await request.json())
        except Exception as exc: return failure(exc)

    @app.post("/api/v1/account-daemon/start")
    async def account_daemon_start(request: Request):
        if account_daemon is None: raise HTTPException(503, "当前工作台未连接设备")
        body = await request.json(); from ..runtime import RunMode
        if body.get("mode") == "execute" and body.get("execute_unlock") != "MULTI-ACCOUNT": raise HTTPException(400, "execute 多账号调度必须输入 MULTI-ACCOUNT")
        if body.get("mode") == "execute" and body.get("execute_serial") != config.serial: raise HTTPException(400, "execute 多账号调度必须确认设备 serial")
        try:
            checked=account_daemon_preflight_data(body)
            if not checked["ok"]:raise ValueError("多账号调度预检未通过: "+"；".join(error for item in checked["accounts"] for error in item["errors"]))
            account_daemon.start(RunMode(str(body.get("mode", "confirm"))), body.get("account_ids"), str(body.get("account_failure_policy") or "stop-all")); return account_daemon.snapshot()
        except Exception as exc: return failure(exc)

    @app.post("/api/v1/account-daemon/pause")
    def account_daemon_pause():
        raise HTTPException(409, "多账号调度暂不支持可恢复暂停；请使用安全停止")

    @app.post("/api/v1/account-daemon/stop")
    def account_daemon_stop():
        if account_daemon is None: raise HTTPException(503, "当前工作台未连接设备")
        account_daemon.stop(); return account_daemon.snapshot()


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















