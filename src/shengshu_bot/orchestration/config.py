from __future__ import annotations

import re
import ast
from dataclasses import dataclass, field
import math
from datetime import datetime, time
from pathlib import Path

import yaml


class AutomationConfigError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("自动化配置无效：\n- " + "\n- ".join(errors))


_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")


@dataclass(frozen=True)
class RoutineDefinition:
    task: str
    priority: int
    interrupts: tuple[str, ...] | None = None
    enabled: bool = True
    inputs: dict = field(default_factory=dict)
    complete_when: str | None = None
    ensure_home_before: bool = True
    ensure_home_after: bool = True
    ensure_home_on_preempt: bool = True


@dataclass(frozen=True)
class ScheduleWindow:
    start: time
    end: time
    weekdays: tuple[int, ...] = (1, 2, 3, 4, 5, 6, 7)

    def active(self, now: datetime) -> bool:
        local = now.timetz().replace(tzinfo=None)
        return now.isoweekday() in self.weekdays and self.start <= local < self.end

    def deadline(self, now: datetime) -> datetime:
        return now.replace(hour=self.end.hour, minute=self.end.minute, second=0, microsecond=0)


@dataclass(frozen=True)
class ScheduledDefinition:
    id: str
    task: str
    priority: int
    windows: tuple[ScheduleWindow, ...]
    interrupts: tuple[str, ...] | None = None
    inputs: dict = field(default_factory=dict)
    enabled: bool = True
    complete_when: str | None = None
    ensure_home_before: bool = True
    ensure_home_after: bool = True
    ensure_home_on_timeout: bool = True

    def active_window(self, now: datetime) -> ScheduleWindow | None:
        return next((window for window in self.windows if window.active(now)), None)


@dataclass(frozen=True)
class AutomationProfile:
    id: str
    name: str
    default_retry_seconds: float
    enabled_interrupts: tuple[str, ...]
    routine: tuple[RoutineDefinition, ...]
    scheduled: tuple[ScheduledDefinition, ...]
    mode: str = 'continuous'

    def interrupts_for(self, task: RoutineDefinition | ScheduledDefinition) -> tuple[str, ...]:
        return self.enabled_interrupts if task.interrupts is None else tuple(item for item in self.enabled_interrupts if item in task.interrupts)


@dataclass(frozen=True)
class AutomationConfig:
    profiles: dict[str, AutomationProfile]


def _clock(value: object, label: str, errors: list[str]) -> time:
    try: return time.fromisoformat(str(value))
    except ValueError: errors.append(f"{label} 必须为 HH:MM"); return time()


def load_automation_config(path: Path) -> AutomationConfig:
    if not path.is_file(): raise AutomationConfigError([f"缺少 {path}，请复制 automation.example.yaml"])
    try: data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc: raise AutomationConfigError([str(exc)]) from exc
    return parse_automation_config(data)


def parse_automation_config(data) -> AutomationConfig:
    errors: list[str] = []
    if not isinstance(data,dict) or not isinstance(data.get('profiles'),dict):raise AutomationConfigError(['profiles 必须为映射'])
    if data.get("schema_version") != 2: errors.append("schema_version 必须为 2；不支持旧执行方案")
    profiles: dict[str, AutomationProfile] = {}
    for profile_id, raw in (data.get("profiles") or {}).items():
        raw = raw or {}; pid = str(profile_id)
        if not _ID.fullmatch(pid): errors.append(f"profile ID 无效: {pid}")
        name=raw.get('name',pid)
        if not isinstance(name,str) or not name.strip():errors.append(f"profile {pid}.name 必须是非空字符串");name=pid
        else:name=name.strip()
        enabled = tuple(map(str, raw.get("enabled_interrupts") or []))
        if len(enabled) != len(set(enabled)): errors.append(f"profile {pid} enabled_interrupts 重复")
        try:
            retry = float(raw.get("default_retry_seconds", 30))
            if not math.isfinite(retry) or retry <= 0: raise ValueError
        except (TypeError, ValueError): errors.append(f"profile {pid}.default_retry_seconds 必须为正数"); retry = 30

        routine: list[RoutineDefinition] = []
        for index, item in enumerate(raw.get("routine") or []):
            item = item or {}; task = str(item.get("task", "")); narrowed = item.get("interrupts")
            if not _ID.fullmatch(task): errors.append(f"profile {pid}.routine[{index}].task 无效")
            priority=item.get("priority",0)
            if type(priority) is not int:errors.append(f"routine {task}.priority 必须为整数");priority=0
            interrupts = tuple(map(str, narrowed)) if narrowed is not None else None
            if interrupts is not None and not set(interrupts) <= set(enabled): errors.append(f"routine {task}.interrupts 只能收窄 profile 白名单")
            active=item.get('enabled',True);inputs=item.get('inputs',{});complete=item.get('complete_when')
            before=item.get('ensure_home_before',True);after=item.get('ensure_home_after',True);on_preempt=item.get('ensure_home_on_preempt',True)
            if 'order' in item:errors.append(f'routine {task}.order 已删除，请使用 priority')
            if type(active) is not bool or not isinstance(inputs,dict) or any(type(value) is not bool for value in (before,after,on_preempt)):errors.append(f'routine {task}: enabled/inputs/主页恢复开关无效')
            if complete is not None and (not isinstance(complete,str) or not complete.strip()):errors.append(f'routine {task}.complete_when 必须是非空表达式');complete=None
            routine.append(RoutineDefinition(task,priority,interrupts,active,inputs,complete.strip() if complete else None,before,after,on_preempt))
        if len({item.task for item in routine}) != len(routine): errors.append(f"profile {pid} 普通任务重复")

        scheduled: list[ScheduledDefinition] = []
        for index, item in enumerate(raw.get("scheduled") or []):
            item = item or {}; sid, task = str(item.get("id", "")), str(item.get("task", "")); narrowed = item.get("interrupts")
            if not _ID.fullmatch(sid): errors.append(f"scheduled[{index}].id 无效")
            if not _ID.fullmatch(task): errors.append(f"scheduled {sid}.task 无效")
            if 'order' in item:errors.append(f'scheduled {sid}.order 已删除，请使用 priority')
            priority=item.get("priority",0)
            if type(priority) is not int:errors.append(f"scheduled {sid}.priority 必须为整数");priority=0
            windows: list[ScheduleWindow] = []
            for wi, window in enumerate(item.get("windows") or []):
                window = window or {}; start = _clock(window.get("start"), f"scheduled {sid}.windows[{wi}].start", errors); end = _clock(window.get("end"), f"scheduled {sid}.windows[{wi}].end", errors)
                if start >= end: errors.append(f"scheduled {sid}.windows[{wi}] 不支持跨午夜且 start 必须早于 end")
                try:
                    weekdays = tuple(map(int, window.get("weekdays") or range(1, 8)))
                    if not weekdays or any(day not in range(1, 8) for day in weekdays): raise ValueError
                except (TypeError, ValueError): errors.append(f"scheduled {sid}.windows[{wi}].weekdays 必须在 1..7"); weekdays = tuple(range(1, 8))
                windows.append(ScheduleWindow(start, end, weekdays))
            if not windows: errors.append(f"scheduled {sid}.windows 不能为空")
            if len(windows)!=len(set(windows)):errors.append(f"scheduled {sid}.windows 不能包含完全重复的窗口")
            interrupts = tuple(map(str, narrowed)) if narrowed is not None else None
            if interrupts is not None and not set(interrupts) <= set(enabled): errors.append(f"scheduled {sid}.interrupts 只能收窄 profile 白名单")
            inputs=item.get('inputs',{});active=item.get('enabled',True);complete=item.get('complete_when')
            before=item.get('ensure_home_before',True);after=item.get('ensure_home_after',True);on_timeout=item.get('ensure_home_on_timeout',True)
            if not isinstance(inputs,dict) or type(active) is not bool or any(type(value) is not bool for value in (before,after,on_timeout)):errors.append(f'scheduled {sid}: enabled/inputs/主页恢复开关无效')
            if complete is not None and (not isinstance(complete,str) or not complete.strip()):errors.append(f'scheduled {sid}.complete_when 必须是非空表达式');complete=None
            scheduled.append(ScheduledDefinition(sid,task,priority,tuple(windows),interrupts,inputs,active,complete.strip() if complete else None,before,after,on_timeout))
        if len({item.id for item in scheduled}) != len(scheduled): errors.append(f"profile {pid} 定时任务 ID 重复")
        if len({item.task for item in scheduled}) != len(scheduled): errors.append(f"profile {pid} 同一 Task 只能配置一个定时条目")
        overlap={item.task for item in routine}&{item.task for item in scheduled}
        if overlap:errors.append(f"profile {pid} Task 不能同时作为普通和定时任务: {', '.join(sorted(overlap))}")
        mode=raw.get('mode','continuous')
        if mode not in {'once','continuous'}:errors.append(f'profile {pid}: mode 必须为 once/continuous')
        if scheduled and mode!='continuous':errors.append(f'profile {pid}: 包含定时任务时 mode 必须为 continuous')
        profiles[pid] = AutomationProfile(pid,name,retry,enabled,tuple(routine),tuple(scheduled),mode)
    if not profiles: errors.append("profiles 不能为空")
    if errors: raise AutomationConfigError(errors)
    return AutomationConfig(profiles)


def validate_complete_when(task, expression: str | None) -> None:
    if expression is None:return
    from ..workflow.expressions import ExpressionEvaluator,ExpressionError
    variables={name:value for name,value in task.variables.items() if value.static}
    try:
        ExpressionEvaluator.validate(expression,set(variables),set())
        tree=ast.parse(expression,mode='eval')
        if any(isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id in {'matches','count','contains'} for node in ast.walk(tree)):
            raise ExpressionError('complete_when 不能使用视觉函数')
        if ExpressionEvaluator.result_types(expression,variables)!={'boolean'}:raise ExpressionError('complete_when 必须返回 boolean')
    except (ExpressionError,KeyError,SyntaxError) as exc:raise AutomationConfigError([f'routine {task.id}.complete_when 无效: {exc}']) from exc
