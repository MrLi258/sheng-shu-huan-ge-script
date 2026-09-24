from __future__ import annotations

from dataclasses import dataclass
import time
from threading import RLock

from ..runtime import TaskStatus
from .arbiter import InterruptSource, InterruptRequest
from datetime import datetime
from ..workflow import WorkflowExecutor
from ..workflow.executor import WorkflowError
from ..runtime import RunMode

# 动作前门禁 fast 检测预算（P95 目标 30ms）；超预算只按 pending drain 结果放行并上报
ACTION_GATE_FAST_BUDGET_SECONDS = 0.030

# 动作前门禁取帧复用窗口：优先复用节点定位（_point）刚截取的最近帧，避免一次点击被强制截两次图；
# 仅当帧龄超过该窗口才重新 capture。0.5s 内画面从“无弹窗”变“有弹窗”概率极低，fast 检测仍在复用帧上运行
ACTION_GATE_FRAME_MAX_AGE = 0.5

# 处理后关闭验证（post-handle verification）：处理工作流"成功"只代表点击跑完，不代表弹窗真消失。
# 处理后等待关闭动画再 fresh 复核；仍在场则同 episode 有限次重复处理，用尽即 fail-closed，
# 避免对关不掉的弹窗无限"假成功"空转（真机 usable-items 曾被无效处理 431 次）。
POST_HANDLE_MAX_ATTEMPTS = 3
POST_HANDLE_SETTLE_SECONDS = 0.3
# stackable 弹窗（同类堆叠，如积压红包）单次 episode 最多消除的实例数硬上限，
# 防止"无限弹出新实例"造成失控；正常堆叠远小于此，且 chain_timeout 同时兜底
STACKABLE_MAX_INSTANCES = 50


class _ProcessingTimer:
    """单弹窗"有效处理时间"计时器（spec 007 M3）。

    timeout 约束的是为该弹窗主动处理的时间：处理 inner 嵌套弹窗期间本弹窗被挂起，
    这段时间 pause() 不计入；inner 处理完 resume() 继续累计。chain timeout 仍用
    墙钟总时长（最终安全闸），不走本计时器。
    """

    __slots__ = ("_clock", "_active", "_segment", "started_at")

    def __init__(self, clock, now: float):
        self._clock = clock
        self._active = 0.0
        self._segment = now
        self.started_at = now

    def pause(self, now: float) -> None:
        if self._segment is not None:
            self._active += now - self._segment
            self._segment = None

    def resume(self, now: float) -> None:
        if self._segment is None:
            self._segment = now

    def reset(self, now: float) -> None:
        """stackable 弹窗消除一个实例、露出下一个时，按新实例重新计时。"""
        self._active = 0.0
        self._segment = now

    def active_seconds(self, now: float) -> float:
        total = self._active
        if self._segment is not None:
            total += now - self._segment
        return max(0.0, total)

@dataclass(frozen=True)
class ActionGateResult:
    """动作前门禁结论。allowed=False 表示本轮处理过弹窗，调用方必须放弃旧坐标并重定位/重试。"""
    allowed: bool
    drained: tuple[str, ...] = ()
    instant_detected: tuple[str, ...] = ()
    budget_exceeded: bool = False
    reason: str = ""

class NestedPopupHandler:
    """The monitor supplies evidence; only the workflow thread invokes handlers."""
    def __init__(self,definitions,library,recognizer,enabled,clock=time.monotonic,sleep=time.sleep,inputs=None,chain_timeout_seconds=180.0,arbiter=None):
        self.definitions,self.library,self.recognizer,self.enabled=definitions,library,recognizer,enabled
        self.clock,self.sleep,self.inputs=clock,sleep,inputs or (lambda _:{});self.chain_timeout_seconds=float(chain_timeout_seconds);self.lock=RLock();self.hits={};self.episodes={};self.pending={};self.cooldown={};self.batch=0;self.stack=[];self.stack_batches=[];self.chain_started=0
        self.error=None;self.staged_definitions=None;self.on_definitions_applied=None;self.arbiter=arbiter;self.pending_detected_at={};self.scoped_ids=set()
        for definition in definitions.values():
            task=definition.handler or library.resolve(definition.task);library.validate(task,definition.workflow)
            signature=task.workflows[definition.workflow].interface
            if signature is not None:
                from ..workflow.parameters import bind_inputs
                bind_inputs(signature.get('inputs',{}),{})

    def stage_definitions(self,definitions):
        for definition in definitions.values():
            task=definition.handler or self.library.resolve(definition.task);self.library.validate(task,definition.workflow)
        with self.lock:self.staged_definitions=definitions

    def push_scoped(self,definitions):
        """任务开始：把任务作用域局域弹窗并入检测合集（id 与已有冲突即报错，不做隐式命名空间）。"""
        for definition in definitions.values():
            task=definition.handler or self.library.resolve(definition.task);self.library.validate(task,definition.workflow)
        with self.lock:
            for key in definitions:
                if key in self.definitions:raise WorkflowError(f'局域弹窗 id 与已有弹窗冲突: {key}')
            self.definitions={**self.definitions,**definitions};self.scoped_ids.update(definitions);snapshot=dict(self.definitions)
        if self.on_definitions_applied:self.on_definitions_applied(snapshot)

    def pop_scoped(self,ids):
        """任务结束：仅移除任务作用域局域弹窗并清理其状态，恢复全局检测合集。"""
        ids=set(ids)
        with self.lock:
            removed={key for key in ids if key in self.definitions and getattr(self.definitions[key],'scope','global')=='task'}
            self.definitions={key:value for key,value in self.definitions.items() if key not in removed}
            self.scoped_ids.difference_update(removed)
            for key in removed:
                self.hits.pop(key,None);self.episodes.pop(key,None);self.pending.pop(key,None);self.pending_detected_at.pop(key,None)
                if self.arbiter:self.arbiter.complete_id(InterruptSource.POPUP,key)
            snapshot=dict(self.definitions)
        if self.on_definitions_applied:self.on_definitions_applied(snapshot)

    def monitor_failed(self,error):
        self.error=error
        if self.arbiter:
            self.arbiter.submit(InterruptRequest('__popup-monitor-error',InterruptSource.POPUP,1000000,datetime.now().astimezone()),preempt=False)

    def sustain_ids(self):
        """已命中但尚未凑齐 stable_hits、且未在处理栈中的弹窗（静止帧需对其做在场维持）。"""
        with self.lock:
            stacked={k for k,_ in self.stack}
            return tuple(k for k in self.hits if k not in self.episodes and k not in stacked)

    def active_enabled(self):
        """monitor/扫描实际检测 id = 外部 enabled 白名单 + 当前任务 push 的 scoped ids。"""
        base=tuple(self.enabled())
        with self.lock:
            extra=tuple(k for k in self.scoped_ids if k in self.definitions)
        return tuple(dict.fromkeys((*base,*extra)))

    def observe(self,found,skipped=()):
        now=self.clock()
        ready=[]
        with self.lock:
            self.batch+=1;seen={d.id for d,_ in found};skip_set=set(skipped)
            for key in tuple(self.hits):
                # 门控跳过（静态画面未评估）的候选保持计数不清零；只有"真评估了却没命中"才清除
                if key not in seen and key not in skip_set:
                    self.hits.pop(key,None);self.episodes.pop(key,None);self.pending.pop(key,None);self.pending_detected_at.pop(key,None)
                    if self.arbiter:self.arbiter.complete_id(InterruptSource.POPUP,key)
            for definition,match in found:
                key=definition.id
                self.hits[key]=self.hits.get(key,0)+1
                # 任务作用域 passive 弹窗：只记录在场，不入 episodes/pending、不提交仲裁
                # （正常路径由任务节点处理；仅弹窗链终检扫描时由 _drain 直接排空）
                if getattr(definition,'passive',False):continue
                if key not in self.episodes and self.hits[key]>=definition.stable_hits:
                    self.episodes[key]=self.batch
                    if getattr(self,'context',None) and self.context.event_sink:self.context.event_sink.publish('popup-candidate-stable',popup_id=key,hits=self.hits[key],detected_at=now,pending_batch=self.batch)
                if key in self.episodes and now>=self.cooldown.get(key,0) and all(key!=active for active,_ in self.stack):
                    if key not in self.pending:
                        self.pending[key]=self.episodes[key];self.pending_detected_at[key]=now
                        if getattr(self,'context',None) and self.context.event_sink:self.context.event_sink.publish('popup-detected',popup_id=key,stage=self.context.frame.get('popup_stage','idle'),detected_at=now)
                        ready.append((definition,match))
                        if self.arbiter:
                            request=InterruptRequest(key,InterruptSource.POPUP,definition.priority,datetime.now().astimezone())
                            if self.arbiter.submit(request,preempt=False) and getattr(self,'context',None) and self.context.event_sink:
                                self.context.event_sink.publish('popup-queued',popup_id=key,stage=self.context.frame.get('popup_stage','idle'))
        return ready

    def _guard(self,context):
        context.preemption.checkpoint(defer_scheduled=True);now=self.clock()
        with self.lock:
            if self.staged_definitions is not None and not self.stack:
                self.definitions=self.staged_definitions;self.staged_definitions=None
                self.hits.clear();self.episodes.clear();self.pending.clear()
                if self.on_definitions_applied:self.on_definitions_applied(self.definitions)
        if self.error:
            context.automation_blocked=True
            raise WorkflowError('弹窗检测失败，停止自动化: '+self.error)
        if self.stack:
            if now-self.chain_started>self.chain_timeout_seconds:raise WorkflowError('弹窗链达到安全时长上限')
            if any(timer.active_seconds(now)>self.definitions[k].timeout_seconds for k,timer in self.stack):raise WorkflowError('弹窗处理超时')

    def _candidate(self):
        with self.lock:
            active={k for k,_ in self.stack};allowed=set(self.active_enabled())
            candidates=[k for k in self.pending if k not in active and k in allowed and (not self.stack_batches or self.episodes.get(k,0)>self.stack_batches[-1])]
            if not candidates:return None
            order={k:i for i,k in enumerate(self.definitions)}
            key=min(candidates,key=lambda k:(-self.definitions[k].priority,order[k]))
            self.pending.pop(key,None);return key

    def _invoke_standalone(self,context,definition):
        values=self.inputs(definition.id) or {}
        result=WorkflowExecutor().run(definition.handler or self.library.resolve(definition.task),context,definition.workflow,inputs=values if definition.workflow=='main' else None,function_inputs=values if definition.workflow!='main' else None)
        if result.status not in {TaskStatus.SUCCESS,TaskStatus.COMPLETED,TaskStatus.DRY_RUN}:raise WorkflowError(result.message or f'弹窗 {definition.id} 处理失败')

    def _verify_closed(self,context,key,*,settle):
        """处理后 fresh 复核该弹窗是否真消失（不传 differ，事件驱动完整检测）。"""
        if settle:self.sleep(POST_HANDLE_SETTLE_SECONDS)  # 等关闭动画，避免动画未完成误判
        found=self.recognizer.detect(context.screenshot(),self.definitions,(key,))
        return not found

    def _handle(self,context,key,invoke,chain_started):
        definition=self.definitions[key]
        if len(self.stack)>=min([definition.max_depth,*[self.definitions[k].max_depth for k,_ in self.stack]]):raise WorkflowError('弹窗嵌套达到安全深度上限')
        confirmed=self.recognizer.detect(context.screenshot(),self.definitions,(key,))
        if not confirmed:
            with self.lock:
                self.pending.pop(key,None)
                self.episodes.pop(key,None)
                self.hits.pop(key,None)
                self.pending_detected_at.pop(key,None)
                if self.arbiter:self.arbiter.complete_id(InterruptSource.POPUP,key)
            if context.event_sink:
                context.event_sink.publish('popup-stale-discarded',popup_id=key,reason='重新截图时弹窗已消失')
            return False
        outer=not self.stack;started=self.clock()
        if outer:self.chain_started=chain_started
        with self.lock:
            # inner 入栈：挂起栈中外层弹窗的有效计时（inner 耗时不计入外层 timeout）
            for _outer_key,outer_timer in self.stack:
                outer_timer.pause(started)
            timer=_ProcessingTimer(self.clock,started)
            self.stack.append((key,timer))
        self.stack_batches.append(self.batch)
        context.popup_active=True
        latency=max(0,self.clock()-self.pending_detected_at.get(key,started))*1000
        if context.event_sink:
            payload=dict(popup_id=key,popup_stack=[k for k,_ in self.stack],confirmed_at=started,confirmation_source='fresh-screenshot',latency_ms=latency,stage=context.frame.get('popup_stage','idle'))
            context.event_sink.publish('popup-started',**payload);context.event_sink.publish('popup-handling-started',**payload)
        success=False
        try:
            invoke(definition)
            attempts=1
            closed=self._verify_closed(context,key,settle=True)
            # 处理后仍在场分两种：
            #  - stackable（同类堆叠，如积压红包）：消一个露出下一个属正常，持续处理到清空，
            #    上限取 STACKABLE_MAX_INSTANCES；
            #  - 非 stackable（点击未生效/需点空白）：同 episode 有限次重复处理，上限 3 次。
            # 均不退回"下一拍重新 detect→stable→confirm"的昂贵路径；用尽/超时仍在场则 fail-closed。
            limit=STACKABLE_MAX_INSTANCES if definition.stackable else POST_HANDLE_MAX_ATTEMPTS
            while not closed and attempts<limit:
                now=self.clock()
                # 整批/弹窗链总时长兜底（stackable 与非 stackable 均适用）
                if outer and now-self.chain_started>self.chain_timeout_seconds:
                    break
                if definition.stackable:
                    # 同类堆叠：消一个露出下一个属正常。每个新实例是一次独立处理，单实例
                    # timeout 必须按实例重新计时——否则积压 N 个、累计耗时必超 timeout 被误杀；
                    # 整批规模由 chain_timeout 与 STACKABLE_MAX_INSTANCES 兜底。
                    with self.lock:self.stack[-1][1].reset(now)
                elif timer.active_seconds(now)>definition.timeout_seconds:
                    break
                invoke(definition);attempts+=1
                closed=self._verify_closed(context,key,settle=True)
            if not closed:
                if definition.stackable:
                    raise WorkflowError(f'弹窗 {key} 同类堆叠，已消除 {attempts} 个后仍有新实例（实例上限 {limit}）或超时，停止以避免无效循环')
                raise WorkflowError(f'弹窗 {key} 处理后仍在场，已尝试 {attempts} 次处理仍未关闭，停止以避免无效循环')
            success=True
            with self.lock:
                self.cooldown[key]=self.clock()+definition.cooldown_seconds
                self.episodes.pop(key,None);self.hits.pop(key,None);self.pending.pop(key,None)
                self.pending_detected_at.pop(key,None)
                if self.arbiter:self.arbiter.complete_id(InterruptSource.POPUP,key)
            return True
        finally:
            if not success:context.automation_blocked=True
            self.stack.pop();self.stack_batches.pop();context.invalidate_visual_state()
            now=self.clock()
            with self.lock:
                # inner 出栈：恢复栈中外层弹窗的有效计时
                for _outer_key,outer_timer in self.stack:
                    outer_timer.resume(now)
            context.popup_active=bool(self.stack)
            if outer:context.interrupt_seconds+=self.clock()-started
            if context.event_sink:
                payload=dict(popup_id=key,success=success,popup_stack=[k for k,_ in self.stack],processing_seconds=max(0,self.clock()-started),stage=context.frame.get('popup_stage','idle'))
                context.event_sink.publish('popup-finished',**payload);context.event_sink.publish('popup-handling-finished',**payload)

    def _drain(self,context,invoke,scan):
        self.context=context;chain_started=self.chain_started if self.stack else self.clock();scanning=scan
        if scanning and context.event_sink:context.event_sink.publish('popup-scan-started',enabled=list(self.enabled()))
        while True:
            self._guard(context)
            if context.debug_controller and context.debug_controller.paused:return
            if context.mode==RunMode.DRY_RUN:return
            key=self._candidate()
            if key:
                if self._handle(context,key,invoke,chain_started):scanning=True
                continue
            if not scanning:return
            active={k for k,_ in self.stack}
            allowed=tuple(k for k in self.active_enabled() if k in self.definitions and k not in active)
            if not allowed:
                if context.event_sink:context.event_sink.publish('popup-scan-clean',enabled=[])
                return
            found=self.recognizer.detect(context.screenshot(),self.definitions,allowed)
            passive_items=[(d,m) for d,m in found if getattr(d,'scope','global')=='task']
            active_items=[(d,m) for d,m in found if getattr(d,'scope','global')!='task']
            # passive 在 observe 内只累计 hits、不入队；active 全局弹窗正常入队
            self.observe(found)
            # 排空型扫描的终检：任务作用域 passive 弹窗露出（无 active 全局弹窗）时直接用其
            # dismiss_workflow 排空（B 关闭后 A 露出即处理；任务收尾时 A 残留也自愈）；
            # 仍有全局弹窗时先让其下一轮处理，保证 B/C 先于 A
            if passive_items and not active_items:
                for d,_m in passive_items:
                    if self._handle(context,d.id,invoke,chain_started):scanning=True
                continue
            if not found:
                if context.event_sink:context.event_sink.publish('popup-scan-clean',enabled=list(allowed))
                return
            limit=self.chain_timeout_seconds
            if self.clock()-chain_started>limit:raise WorkflowError('Popup 状态持续不稳定，弹窗链达到安全时长上限')
            with self.lock:
                ready=any(k in self.pending and k not in active for k in allowed)
            if not ready:
                interval=min(self.definitions[d.id].poll_interval_seconds for d,_ in found)
                self.sleep(interval)

    def drain(self,context):
        try:self._drain(context,lambda definition:self._invoke_standalone(context,definition),True)
        except Exception as exc:
            context.automation_blocked=True
            if context.event_sink:context.event_sink.publish('popup-blocked-stage',stage=context.frame.get('popup_stage','idle'),error=str(exc))
            raise

    def handle_request(self,context,request=None):
        context.frame['popup_stage']='idle'
        try:
            self.drain(context)
            return not context.automation_blocked
        except Exception as exc:
            context.automation_blocked=True
            self.error=str(exc)
            if context.event_sink:context.event_sink.publish('popup-blocked-stage',stage=context.frame.get('popup_stage','idle'),error=str(exc))
            return False

    def checkpoint(self,executor):
        context=executor.context
        self._drain(context,lambda definition:executor.invoke(definition.handler or self.library.resolve(definition.task),definition.workflow,isolated=True),False)

    def _instant_queue(self,found,allowed_ids):
        """fast 通道命中：豁免 stable_hits 当轮强制入队（仅动作前门禁使用）。返回新入队 id（保序去重）。"""
        now=self.clock();queued=[]
        with self.lock:
            stacked={k for k,_ in self.stack}
            for definition,_match in found:
                key=definition.id
                if key in stacked or key not in allowed_ids:continue
                self.hits[key]=max(self.hits.get(key,0),definition.stable_hits)
                self.episodes.setdefault(key,self.batch)
                if key not in self.pending:
                    self.pending[key]=self.episodes[key];self.pending_detected_at[key]=now;queued.append(key)
        return queued

    def action_gate(self,executor,*,node_id,action_kind):
        """tap/input-text/swipe 发出设备调用前的强制门禁（契约 C3）。在工作线程、禁点检查之后调用。"""
        context=executor.context
        if context.mode==RunMode.DRY_RUN:
            return ActionGateResult(allowed=True,reason='dry-run')
        drained=[]
        def invoke(definition):
            drained.append(definition.id)
            executor.invoke(definition.handler or self.library.resolve(definition.task),definition.workflow,isolated=True)
        # 1) _guard（抢占/错误态/超时） 2) 处理 monitor 已入队的 pending（不主动扫描）
        self._drain(context,invoke,False)
        start=self.clock()
        frame_source=getattr(context,'frame_source',None)
        if frame_source is not None:
            point_revision=context.screen_revision
            snapshot=frame_source.latest(max_age=ACTION_GATE_FRAME_MAX_AGE)
            if snapshot.revision<=point_revision:
                snapshot=frame_source.capture()
            screen=snapshot.screen;revision=snapshot.revision
        else:
            screen=context.screenshot();revision=context.screen_revision
        found=self.recognizer.detect(screen,self.definitions,tuple(self.enabled()),mode='fast',frame_revision=revision)
        # passive 局域弹窗不参与动作前 instant 抢占（由任务节点/终检处理），避免正常流程被重复打断
        found=[(d,m) for d,m in found if not getattr(d,'passive',False)]
        elapsed=self.clock()-start;elapsed_ms=max(0,int(elapsed*1000))
        if elapsed>ACTION_GATE_FAST_BUDGET_SECONDS:
            # 超预算：放弃当轮 instant 检测，只按 pending drain 结果放行（fail-open 于时效，安全由 monitor/节点 checkpoint 兜底）
            result=ActionGateResult(allowed=True,drained=tuple(dict.fromkeys(drained)),budget_exceeded=True,reason='fast 检测超 30ms 预算，按 drain 结果放行')
        else:
            instant=self._instant_queue(found,set(self.enabled())) if found else []
            if instant:
                self._drain(context,invoke,False)
            drained=tuple(dict.fromkeys(drained));instant=tuple(dict.fromkeys(instant))
            handled=bool(drained or instant)
            result=ActionGateResult(allowed=not handled,drained=drained,instant_detected=instant,reason='' if not handled else '动作前检测到并处理弹窗，坐标作废重试')
        if context.event_sink:
            context.event_sink.publish('popup-action-gated',node_id=node_id,action_kind=action_kind,allowed=result.allowed,
                drained=list(result.drained),instant_detected=list(result.instant_detected),budget_exceeded=result.budget_exceeded,fast_elapsed_ms=elapsed_ms,
                stage=context.frame.get('popup_stage','idle'))
        return result
