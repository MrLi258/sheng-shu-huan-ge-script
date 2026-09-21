from __future__ import annotations

import re
import ast
from dataclasses import dataclass, field, replace
import math
from datetime import datetime, time
from pathlib import Path

import yaml


class AutomationConfigError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("自动化配置无效：\n- " + "\n- ".join(errors))


_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")

def _failure_policy(item, label, errors):
    value=item.get('failure_policy','skip-round')
    if value not in {'skip-round','stop-account'}:
        errors.append(f'{label}.failure_policy 必须为 skip-round 或 stop-account')
        return 'skip-round'
    return value

def _completion_target(item, label, complete, errors):
    if 'completion_target' not in item:return None
    value=item.get('completion_target')
    if type(value) not in {int,float} or not math.isfinite(value):
        errors.append(f'{label}.completion_target 必须是有限数字')
        return None
    if complete is not None:errors.append(f'{label} 不能同时配置 completion_target 和 complete_when')
    return value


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
    interrupt_inputs: dict = field(default_factory=dict)
    post_delay_seconds: float = 0
    failure_policy: str = "skip-round"
    completion_target: int | float | None = None

@dataclass(frozen=True)
class RandomDefinition:
    task: str
    anchor_template: str
    priority: int = 0
    interrupts: tuple[str, ...] | None = None
    enabled: bool = True
    inputs: dict = field(default_factory=dict)
    complete_when: str | None = None
    ensure_home_before: bool = True
    ensure_home_after: bool = True
    interrupt_inputs: dict = field(default_factory=dict)
    post_delay_seconds: float = 0
    failure_policy: str = "skip-round"
    completion_target: int | float | None = None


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
    interrupt_inputs: dict = field(default_factory=dict)
    post_delay_seconds: float = 0
    failure_policy: str = "skip-round"
    completion_target: int | float | None = None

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
    random: tuple[RandomDefinition, ...] = ()
    round_sequence: tuple[dict, ...] = ()
    mode: str = 'continuous'
    interrupt_inputs: dict = field(default_factory=dict)
    scene_recovery_attempts: int = 1
    chain_timeout_seconds: float = 180.0

    def interrupts_for(self, task: RoutineDefinition | ScheduledDefinition | RandomDefinition) -> tuple[str, ...]:
        return self.enabled_interrupts if task.interrupts is None else tuple(item for item in self.enabled_interrupts if item in task.interrupts)


@dataclass(frozen=True)
class AutomationConfig:
    profiles: dict[str, AutomationProfile]


def enabled_entries(profile: AutomationProfile):
    return tuple(entry for entry in (*profile.routine,*profile.scheduled,*profile.random) if entry.enabled)

def enabled_profile_data(raw):
    """Return the executable part of a profile without validating disabled task drafts."""
    result=dict(raw or {})
    for key in ('routine','scheduled','random'):
        result[key]=[dict(entry) for entry in result.get(key,[]) if isinstance(entry,dict) and entry.get('enabled',True) is not False]
    routine={str(entry.get('task')) for entry in result['routine']}
    sequence=[]
    for item in result.get('round_sequence',[]):
        if not isinstance(item,dict) or not isinstance(item.get('tasks'),list):sequence.append(item);continue
        tasks=[task for task in item['tasks'] if str(task) in routine]
        if tasks:sequence.append({**item,'tasks':tasks})
    result['round_sequence']=sequence
    return result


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
        interrupt_inputs = raw.get('interrupt_inputs') or {}
        if not isinstance(interrupt_inputs,dict): errors.append(f"profile {pid}.interrupt_inputs 必须为映射"); interrupt_inputs={}
        elif any(str(key) not in enabled or not isinstance(value,dict) for key,value in interrupt_inputs.items()): errors.append(f"profile {pid}.interrupt_inputs 必须只包含白名单弹窗且值为映射")
        if len(enabled) != len(set(enabled)): errors.append(f"profile {pid} enabled_interrupts 重复")
        try:
            retry = float(raw.get("default_retry_seconds", 30))
            if not math.isfinite(retry) or retry <= 0: raise ValueError
        except (TypeError, ValueError): errors.append(f"profile {pid}.default_retry_seconds 必须为正数"); retry = 30
        scene_attempts=raw.get('scene_recovery_attempts',1)
        if type(scene_attempts) is not int or not 1<=scene_attempts<=100:errors.append(f'profile {pid}.scene_recovery_attempts 必须是 1..100 的整数');scene_attempts=1
        chain_timeout=raw.get('chain_timeout_seconds',180)
        if type(chain_timeout) not in (int,float) or not math.isfinite(chain_timeout) or chain_timeout<=0:errors.append(f'profile {pid}.chain_timeout_seconds 必须为正数');chain_timeout=180.0

        routine: list[RoutineDefinition] = []
        for index, item in enumerate(raw.get("routine") or []):
            item = item or {}; task = str(item.get("task", "")); narrowed = item.get("interrupts")
            if not _ID.fullmatch(task): errors.append(f"profile {pid}.routine[{index}].task 无效")
            priority=0
            if 'priority' in item:errors.append(f'routine {task}.priority 已删除，请使用 round_sequence')
            interrupts = tuple(map(str, narrowed)) if narrowed is not None else None
            if interrupts is not None and not set(interrupts) <= set(enabled): errors.append(f"routine {task}.interrupts 只能收窄 profile 白名单")
            active=item.get('enabled',True);inputs=item.get('inputs',{});complete=item.get('complete_when')
            before=item.get('ensure_home_before',True);after=item.get('ensure_home_after',True);on_preempt=item.get('ensure_home_on_preempt',True)
            if 'order' in item:errors.append(f'routine {task}.order 已删除，请使用 priority')
            if type(active) is not bool or not isinstance(inputs,dict) or any(type(value) is not bool for value in (before,after,on_preempt)):errors.append(f'routine {task}: enabled/inputs/主页恢复开关无效')
            if complete is not None and (not isinstance(complete,str) or not complete.strip()):errors.append(f'routine {task}.complete_when 必须是非空表达式');complete=None
            popup_inputs=item.get('interrupt_inputs') or {}
            if not isinstance(popup_inputs,dict) or any(str(key) not in enabled or not isinstance(value,dict) for key,value in popup_inputs.items()): errors.append(f"routine {task}.interrupt_inputs 无效") ; popup_inputs={}
            delay=item.get('post_delay_seconds',0)
            if type(delay) not in (int,float) or not math.isfinite(delay) or delay<0:errors.append(f'routine {task}.post_delay_seconds 必须为非负数');delay=0
            routine.append(RoutineDefinition(task,priority,interrupts,active,inputs,complete.strip() if complete else None,before,after,on_preempt,popup_inputs,delay,_failure_policy(item,f'routine {task}',errors),_completion_target(item,f'routine {task}',complete,errors)))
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
            popup_inputs=item.get('interrupt_inputs') or {}
            if not isinstance(popup_inputs,dict) or any(str(key) not in enabled or not isinstance(value,dict) for key,value in popup_inputs.items()): errors.append(f"scheduled {sid}.interrupt_inputs 无效"); popup_inputs={}
            delay=item.get('post_delay_seconds',0)
            if type(delay) not in (int,float) or not math.isfinite(delay) or delay<0:errors.append(f'scheduled {sid}.post_delay_seconds 必须为非负数');delay=0
            scheduled.append(ScheduledDefinition(sid,task,priority,tuple(windows),interrupts,inputs,active,complete.strip() if complete else None,before,after,on_timeout,popup_inputs,delay,_failure_policy(item,f'scheduled {sid}',errors),_completion_target(item,f'scheduled {sid}',complete,errors)))
        if len({item.id for item in scheduled}) != len(scheduled): errors.append(f"profile {pid} 定时任务 ID 重复")
        if len({item.task for item in scheduled}) != len(scheduled): errors.append(f"profile {pid} 同一 Task 只能配置一个定时条目")
        overlap={item.task for item in routine}&{item.task for item in scheduled}
        if overlap:errors.append(f"profile {pid} Task 不能同时作为普通和定时任务: {', '.join(sorted(overlap))}")
        mode=raw.get('mode','continuous')
        if mode not in {'once','continuous'}:errors.append(f'profile {pid}: mode 必须为 once/continuous')
        if scheduled and mode!='continuous':errors.append(f'profile {pid}: 包含定时任务时 mode 必须为 continuous')
        random_defs=[]
        for index,item in enumerate(raw.get('random') or []):
            item=item or {};task=str(item.get('task',''));template=str(item.get('anchor_template',''));priority=item.get('priority',0)
            if not _ID.fullmatch(task):errors.append(f'random[{index}].task 无效')
            if not template:errors.append(f'random {task}.anchor_template 不能为空')
            if type(priority) is not int:errors.append(f'random {task}.priority 必须为整数');priority=0
            delay=item.get('post_delay_seconds',0)
            if type(delay) not in (int,float) or not math.isfinite(delay) or delay<0:errors.append(f'random {task}.post_delay_seconds 必须为非负数');delay=0
            interrupts=tuple(map(str,item['interrupts'])) if item.get('interrupts') is not None else None
            if interrupts is not None and not set(interrupts)<=set(enabled):errors.append(f'random {task}.interrupts 只能收窄 profile 白名单')
            active=item.get('enabled',True);inputs=item.get('inputs',{});complete=item.get('complete_when');before=item.get('ensure_home_before',True);after=item.get('ensure_home_after',True);popup_inputs=item.get('interrupt_inputs') or {}
            if type(active) is not bool or not isinstance(inputs,dict) or any(type(value) is not bool for value in (before,after)):errors.append(f'random {task}: enabled/inputs/主页恢复开关无效')
            if complete is not None and (not isinstance(complete,str) or not complete.strip()):errors.append(f'random {task}.complete_when 必须是非空表达式');complete=None
            if not isinstance(popup_inputs,dict) or any(str(key) not in enabled or not isinstance(value,dict) for key,value in popup_inputs.items()):errors.append(f'random {task}.interrupt_inputs 无效');popup_inputs={}
            random_defs.append(RandomDefinition(task,template,priority,interrupts,active,inputs,complete.strip() if complete else None,before,after,popup_inputs,delay,_failure_policy(item,f'random {task}',errors),_completion_target(item,f'random {task}',complete,errors)))
        if len({item.task for item in random_defs})!=len(random_defs):errors.append(f'profile {pid} 随机任务重复')
        sequence=[]
        for index,item in enumerate(raw.get('round_sequence') or []):
            item=item or {};tasks=item.get('tasks');repeat=item.get('repeat',1)
            if not isinstance(tasks,list) or not tasks or any(not _ID.fullmatch(str(x)) for x in tasks):errors.append(f'profile {pid}.round_sequence[{index}].tasks 无效');tasks=[]
            if type(repeat) is not int or not 1<=repeat<=100:errors.append(f'profile {pid}.round_sequence[{index}].repeat 必须是 1..100 的整数');repeat=1
            sequence.append({'tasks':tuple(map(str,tasks)),'repeat':repeat})
        overlap={item.task for item in routine}&({item.task for item in scheduled}|{item.task for item in random_defs})
        if overlap:errors.append(f"profile {pid} Task 不能同时属于多种启动方式: {', '.join(sorted(overlap))}")
        sequence_tasks={task for item in sequence for task in item['tasks']}
        routine_tasks={item.task for item in routine}
        if sequence_tasks-routine_tasks:errors.append(f"profile {pid}.round_sequence 只能引用普通任务: {', '.join(sorted(sequence_tasks-routine_tasks))}")
        profiles[pid] = AutomationProfile(pid,name,retry,enabled,tuple(routine),tuple(scheduled),tuple(random_defs),tuple(sequence),mode,interrupt_inputs,scene_attempts,float(chain_timeout))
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


def resolve_completion(entry, task):
    """Resolve the user target to the existing expression engine once."""
    if entry.completion_target is None:
        validate_complete_when(task,entry.complete_when)
        return entry,None
    metric=task.completion_metric
    if metric is None:raise AutomationConfigError([f'routine {task.id}.completion_target 无效: Task 未声明 completion_metric'])
    target=entry.completion_target
    if metric['cast']=='integer' and type(target) is not int:
        raise AutomationConfigError([f'routine {task.id}.completion_target 必须是整数'])
    symbol={'lte':'<=','gte':'>=','eq':'=='}[metric['operator']]
    expression=f"{metric['cast'] == 'integer' and 'int' or 'float'}({metric['variable']}) {symbol} {target!r}"
    validate_complete_when(task,expression)
    return replace(entry,complete_when=expression),{**metric,'target':target}


def resolve_profile_completions(profile, tasks):
    metrics={}
    def resolve(entries):
        output=[]
        for entry in entries:
            if not entry.enabled:
                output.append(entry)
                continue
            resolved,metric=resolve_completion(entry,tasks[entry.task])
            output.append(resolved)
            if metric is not None:metrics[entry.task]=metric
        return tuple(output)
    return replace(profile,routine=resolve(profile.routine),scheduled=resolve(profile.scheduled),random=resolve(profile.random)),metrics
