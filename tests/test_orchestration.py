from datetime import datetime
import pytest
from shengshu_bot.orchestration.config import AutomationConfigError,parse_automation_config
from shengshu_bot.orchestration.scheduler import Scheduler
from shengshu_bot.orchestration.arbiter import RuntimeArbiter
from shengshu_bot.runtime import PreemptionToken,TaskResult,TaskStatus

def test_once_priority_disabled_failure_and_home_gate():
    profile=parse_automation_config({'schema_version':2,'profiles':{'default':{'name':'日常','mode':'once','routine':[{'task':'a'},{'task':'b'},{'task':'off','enabled':False}],'round_sequence':[{'tasks':['b','a','off'],'repeat':1}]}}}).profiles['default']
    seen=[]
    def run(task,deadline):
        seen.append(task)
        return TaskResult(TaskStatus.FAILED if task=='b' else TaskStatus.SUCCESS,'result',home_verified=True)
    scheduler=Scheduler(profile,run,RuntimeArbiter(PreemptionToken()))
    assert scheduler.run_once() and scheduler.run_once()
    assert not scheduler.run_once()
    assert seen==['b','a']
    assert profile.name=='日常'
    broken=Scheduler(profile,lambda *_:TaskResult(TaskStatus.FAILED,'not home',home_verified=False),RuntimeArbiter(PreemptionToken()))
    assert broken.run_once()
    assert not broken.run_once()

def test_continuous_rounds_cooldown_and_success_repeats():
    from shengshu_bot.orchestration.clock import FakeRuntimeClock
    base={'schema_version':2,'profiles':{'default':{'mode':'continuous','default_retry_seconds':10,'routine':[{'task':'a'},{'task':'b'}]}}}
    profile=parse_automation_config(base).profiles['default'];clock=FakeRuntimeClock(datetime(2026,8,31,7,0));seen=[]
    scheduler=Scheduler(profile,lambda task,_:(seen.append(task) or TaskResult(TaskStatus.FAILED if task=='a' else TaskStatus.SUCCESS,'',home_verified=True)),RuntimeArbiter(PreemptionToken()),clock=clock)
    assert scheduler.run_once() and scheduler.run_once() and not scheduler.run_once()
    clock.advance(10)
    assert scheduler.run_once() and scheduler.run_once()
    assert seen==['a','b','a','b']

def test_schema_v2_rejects_order_and_old_version():
    with pytest.raises(AutomationConfigError,match='schema_version'):
        parse_automation_config({'schema_version':1,'profiles':{'default':{}}})
    with pytest.raises(AutomationConfigError,match='order'):
        parse_automation_config({'schema_version':2,'profiles':{'default':{'routine':[{'task':'a','order':0}]}}})
    with pytest.raises(AutomationConfigError,match='order'):
        parse_automation_config({'schema_version':2,'profiles':{'default':{'scheduled':[{'id':'slot','task':'a','order':0,'windows':[{'start':'01:00','end':'02:00'}]}]}}})
    with pytest.raises(AutomationConfigError,match='round_sequence'):
        parse_automation_config({'schema_version':2,'profiles':{'default':{'routine':[{'task':'a','priority':1}]}}})

def test_completed_and_complete_when_silence_only_current_plan_run():
    raw={'schema_version':2,'profiles':{'default':{'mode':'continuous','routine':[{'task':'a','complete_when':'done'},{'task':'b'}],'round_sequence':[{'tasks':['a','b'],'repeat':1}]}}}
    profile=parse_automation_config(raw).profiles['default'];done=False;seen=[]
    def run(task,_):
        nonlocal done
        seen.append(task)
        if task=='a':done=True;return TaskResult(TaskStatus.SUCCESS,'')
        return TaskResult(TaskStatus.COMPLETED,'')
    scheduler=Scheduler(profile,run,RuntimeArbiter(PreemptionToken()),complete=lambda entry:done if entry.task=='a' else False)
    assert scheduler.run_once() and scheduler.run_once()
    assert not scheduler.run_once() and seen==['a','b']
    states={item.task_id:item for item in scheduler.state.snapshot().tasks}
    assert states['a'].silent and states['a'].completion_reason=='complete_when 已满足'
    assert states['b'].silent and states['b'].completion_reason=='return completed'
    assert states['a'].completion_source=='condition'
    assert states['b'].completion_source=='workflow-return'

def test_scheduled_window_missed_at_boundary_without_preemption():
    from shengshu_bot.orchestration.clock import FakeRuntimeClock
    raw={'schema_version':2,'profiles':{'default':{'routine':[],'scheduled':[{'id':'timed','task':'task','windows':[{'start':'07:01','end':'07:02'}]}]}}}
    clock=FakeRuntimeClock(datetime(2026,8,31,7,0));token=PreemptionToken();seen=[]
    scheduler=Scheduler(parse_automation_config(raw).profiles['default'],lambda *args:seen.append(args),RuntimeArbiter(token),clock=clock)
    clock.advance(180)
    assert not scheduler.run_once() and not seen and not token.pending()
    assert any(e.kind=='schedule-missed' for e in scheduler.state.snapshot().events)

def test_scheduled_priority_queue_and_waiting_deadline():
    from shengshu_bot.orchestration.clock import FakeRuntimeClock
    raw={'schema_version':2,'profiles':{'default':{'mode':'continuous','scheduled':[
        {'id':'hourly','task':'hourly','priority':100,'windows':[{'start':'11:00','end':'11:05'}]},
        {'id':'rare','task':'rare','priority':300,'windows':[{'start':'11:00','end':'11:20'}]},
    ]}}}
    clock=FakeRuntimeClock(datetime(2026,8,31,10,59));seen=[]
    def run(task,_):
        seen.append(task)
        if task=='rare':clock.advance(6*60)
        return TaskResult(TaskStatus.SUCCESS,'',home_verified=True)
    scheduler=Scheduler(parse_automation_config(raw).profiles['default'],run,RuntimeArbiter(PreemptionToken()),clock=clock)
    clock.advance(60);scheduler.poll_schedules();assert scheduler.run_once();assert scheduler.run_once()
    assert seen==['rare']
    assert any(event.kind=='schedule-missed' and event.task_id=='hourly' for event in scheduler.state.snapshot().events)

def test_scheduled_completion_resets_each_local_day():
    from shengshu_bot.orchestration.clock import FakeRuntimeClock
    raw={'schema_version':2,'profiles':{'default':{'mode':'continuous','scheduled':[{'id':'boss','task':'boss','complete_when':'done','windows':[{'start':'11:00','end':'11:20'},{'start':'14:00','end':'14:20'}]}]}}}
    clock=FakeRuntimeClock(datetime(2026,8,31,10,59));seen=[]
    scheduler=Scheduler(parse_automation_config(raw).profiles['default'],lambda task,_:(seen.append((task,clock.now().date())) or TaskResult(TaskStatus.SUCCESS,'',home_verified=True)),RuntimeArbiter(PreemptionToken()),clock=clock,complete=lambda _:True)
    clock.advance(60);assert scheduler.run_once()
    clock.advance(3*60*60);assert scheduler.run_once();assert len(seen)==1
    clock.advance(20*60*60);assert not scheduler.run_once();assert scheduler.state.get('boss').completion_source is None
    clock.advance(60*60);assert scheduler.run_once();assert len(seen)==2

def test_schedule_config_recovery_defaults_and_exclusive_task():
    profile=parse_automation_config({'schema_version':2,'profiles':{'default':{'mode':'continuous','routine':[{'task':'normal'}],'scheduled':[{'id':'boss','task':'boss','enabled':False,'complete_when':'done','windows':[{'start':'11:00','end':'11:20'}]}]}}}).profiles['default']
    assert profile.routine[0].ensure_home_before and profile.routine[0].ensure_home_after and profile.routine[0].ensure_home_on_preempt
    assert profile.scheduled[0].ensure_home_before and profile.scheduled[0].ensure_home_after and profile.scheduled[0].ensure_home_on_timeout
    assert profile.scene_recovery_attempts==1
    assert profile.chain_timeout_seconds==180
    assert parse_automation_config({'schema_version':2,'profiles':{'default':{'chain_timeout_seconds':120}}}).profiles['default'].chain_timeout_seconds==120
    with pytest.raises(AutomationConfigError,match='不能同时'):
        parse_automation_config({'schema_version':2,'profiles':{'default':{'mode':'continuous','routine':[{'task':'same'}],'scheduled':[{'id':'same','task':'same','windows':[{'start':'11:00','end':'11:20'}]}]}}})

def test_explicit_sequence_random_once_per_round_and_post_delay():
    from shengshu_bot.orchestration.clock import FakeRuntimeClock
    raw={'schema_version':2,'profiles':{'default':{'mode':'continuous','default_retry_seconds':5,
        'routine':[{'task':'a','post_delay_seconds':2},{'task':'b'},{'task':'c'},{'task':'d'},{'task':'e'}],
        'round_sequence':[{'tasks':['a'],'repeat':4},{'tasks':['b','c'],'repeat':2},{'tasks':['c','d','e'],'repeat':1}],
        'random':[{'task':'event','anchor_template':'entry','priority':200}]}}}
    profile=parse_automation_config(raw).profiles['default'];clock=FakeRuntimeClock(datetime(2026,8,31,7));seen=[]
    scheduler=Scheduler(profile,lambda task,_:(seen.append(task) or TaskResult(TaskStatus.SUCCESS,'')),RuntimeArbiter(PreemptionToken()),clock=clock,detect_random=lambda skipped:next((item for item in profile.random if item.task not in skipped),None))
    assert scheduler.run_once() and seen==['event']
    assert scheduler.run_once() and seen[-1]=='a'
    assert not scheduler.run_once();clock.advance(2)
    while len(seen)<12:assert scheduler.run_once() or scheduler._post_delay_until is not None;clock.advance(2)
    assert seen==['event','a','a','a','a','b','c','b','c','c','d','e']
    assert not scheduler.run_once();clock.advance(5)
    assert scheduler.run_once() and seen[-1]=='event'

def test_skipped_task_continues_and_does_not_complete_when_condition_is_true():
    from shengshu_bot.orchestration.clock import FakeRuntimeClock
    raw={'schema_version':2,'profiles':{'default':{'mode':'continuous','default_retry_seconds':10,
        'routine':[{'task':'a','complete_when':'done'},{'task':'b'}]}}}
    profile=parse_automation_config(raw).profiles['default'];clock=FakeRuntimeClock(datetime(2026,8,31,7))
    seen=[]
    def run(task,_):
        seen.append(task);return TaskResult(TaskStatus.SKIPPED if task=='a' else TaskStatus.SUCCESS,'skip',home_verified=True)
    scheduler=Scheduler(profile,run,RuntimeArbiter(PreemptionToken()),clock=clock,complete=lambda _:bool(seen))
    assert scheduler.run_once() and scheduler.run_once() and seen==['a','b']
    assert scheduler.state.get('a').status.name.lower()=='skipped'
    clock.advance(10)
    assert scheduler.run_once() and seen[-1]=='a'

def test_skipped_task_with_unverified_home_stops_scheduler():
    raw={'schema_version':2,'profiles':{'default':{'mode':'continuous','routine':[{'task':'a'},{'task':'b'}]}}}
    profile=parse_automation_config(raw).profiles['default'];seen=[]
    scheduler=Scheduler(profile,lambda task,_:(seen.append(task) or TaskResult(TaskStatus.SKIPPED,'blocked',home_verified=False)),RuntimeArbiter(PreemptionToken()))
    assert scheduler.run_once() and seen==['a']
    assert not scheduler.run_once()
